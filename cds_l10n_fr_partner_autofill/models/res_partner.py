# -*- coding: utf-8 -*-
import logging
import re
import time

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

API_URL = "https://recherche-entreprises.api.gouv.fr/search"
API_TIMEOUT = 10
API_PAUSE = 0.15  # the open API allows 7 calls per second
BATCH_NOW = 40  # contacts updated at once from the list, the others by the scheduled action

# INSEE "tranche d'effectif salarié"
HEADCOUNT_RANGES = [
    ("NN", "Non-employer"), ("00", "0 employee"), ("01", "1-2"), ("02", "3-5"), ("03", "6-9"),
    ("11", "10-19"), ("12", "20-49"), ("21", "50-99"), ("22", "100-199"), ("31", "200-249"),
    ("32", "250-499"), ("41", "500-999"), ("42", "1,000-1,999"), ("51", "2,000-4,999"),
    ("52", "5,000-9,999"), ("53", "10,000 or more"),
]

# Most frequent INSEE legal categories (level 3); other codes are shown as the code itself.
LEGAL_FORMS = {
    "1000": "Entrepreneur individuel", "5202": "Société en nom collectif", "5306": "Société en commandite simple",
    "5410": "SARL nationale", "5422": "SARL immobilière", "5426": "SARL immobilière de gestion",
    "5430": "SAFER en SARL", "5431": "SARL mixte d'intérêt agricole", "5432": "SARL d'intérêt collectif agricole",
    "5442": "SARL d'attribution", "5443": "SARL coopérative de construction", "5451": "SARL coopérative de consommation",
    "5453": "SARL coopérative artisanale", "5454": "SARL coopérative d'intérêt maritime", "5455": "SARL coopérative de transport",
    "5458": "SARL coopérative ouvrière de production (SCOP)", "5459": "SARL union de sociétés coopératives",
    "5460": "Autre SARL coopérative", "5470": "Société de participations financières de profession libérale (SARL)",
    "5485": "Société d'exercice libéral à responsabilité limitée", "5498": "SARL unipersonnelle (EURL)",
    "5499": "Société à responsabilité limitée (SARL)", "5505": "SA à participation ouvrière à conseil d'administration",
    "5510": "SA nationale à conseil d'administration", "5515": "SA d'économie mixte à conseil d'administration",
    "5558": "SA coopérative ouvrière de production (SCOP) à conseil d'administration",
    "5560": "Autre SA coopérative à conseil d'administration", "5599": "SA à conseil d'administration (s.a.i.)",
    "5699": "SA à directoire (s.a.i.)", "5710": "Société par actions simplifiée (SAS)",
    "5720": "Société par actions simplifiée à associé unique (SASU)", "5785": "Société d'exercice libéral par action simplifiée",
    "6540": "Société civile immobilière", "6599": "Autre société civile",
    "7210": "Commune et commune nouvelle", "7220": "Département", "7229": "Autre collectivité territoriale",
    "7312": "Commune associée et commune déléguée", "7348": "Communauté d'agglomération",
    "7379": "Établissement public administratif local", "7381": "Organisme consulaire",
    "7383": "Établissement public national à caractère administratif", "7389": "Autre établissement public national administratif",
    "7470": "Groupement d'intérêt public (GIP)", "7490": "Autre personne morale de droit administratif",
    "8110": "Régime général de la Sécurité Sociale", "8210": "Mutuelle", "8250": "Assurance mutuelle agricole",
    "8290": "Autre organisme mutualiste", "8510": "Comité social économique d'entreprise",
    "9110": "Syndicat de copropriété", "9150": "Association syndicale libre", "9210": "Association non déclarée",
    "9220": "Association déclarée", "9221": "Association déclarée d'insertion par l'économique",
    "9222": "Association intermédiaire", "9223": "Groupement d'employeurs",
    "9230": "Association déclarée, reconnue d'utilité publique", "9240": "Congrégation",
    "9260": "Association de droit local (Bas-Rhin, Haut-Rhin et Moselle)", "9300": "Fondation",
    "9900": "Autre personne morale de droit privé", "5800": "Société européenne", "6316": "Coopérative d'utilisation de matériel agricole en commun (CUMA)",
    "6317": "Société coopérative agricole", "6532": "Société civile d'intérêt collectif agricole (SICA)",
    "6558": "Société civile professionnelle", "5532": "Société d'intérêt collectif agricole (SICA)",
    "5547": "SA coopérative d'intérêt collectif (SCIC) à conseil d'administration",
    "5385": "Société d'exercice libéral en commandite par actions",
    "4110": "Établissement public national à caractère industriel ou commercial doté d'un comptable public",
    "4120": "Établissement public national à caractère industriel ou commercial non doté d'un comptable public",
    "4140": "Établissement public local à caractère industriel ou commercial", "4160": "Institution Banque de France",
}


def _digits(value):
    return re.sub(r"\D", "", value or "")


def _fr_vat_from_siren(siren):
    """Intra-community VAT number of a French company, computed from its SIREN."""
    siren = _digits(siren)
    if len(siren) != 9:
        return False
    return "FR%02d%s" % ((12 + 3 * (int(siren) % 97)) % 97, siren)


class ResPartner(models.Model):
    _inherit = "res.partner"

    cds_fr_ape_code = fields.Char(string="APE / NAF code (2008)")
    cds_fr_ape_code_naf25 = fields.Char(string="NAF 2025 code", help="Code of the NAF 2025 nomenclature (in force on 01/01/2027).")
    cds_fr_legal_form_code = fields.Char(string="INSEE legal category")
    cds_fr_legal_form = fields.Char(string="Legal category", compute="_compute_cds_fr_legal_form")
    cds_fr_creation_date = fields.Date(string="Creation date (SIRENE)")
    cds_fr_headcount_range = fields.Selection(HEADCOUNT_RANGES, string="Headcount range")
    cds_fr_headcount_year = fields.Char(string="Headcount year")
    cds_fr_state = fields.Selection([("A", "Active"), ("C", "Closed")], string="SIRENE status")
    cds_fr_insee_city_code = fields.Char(string="INSEE city code")
    cds_fr_epci = fields.Char(string="EPCI (SIREN)", help="Intercommunality the establishment belongs to.")
    cds_fr_idcc = fields.Char(string="Collective agreements (IDCC)")
    cds_fr_is_ess = fields.Boolean(string="Social and solidarity economy (ESS)")
    cds_fr_siae_type = fields.Char(string="SIAE type", help="Type of inclusion structure, e.g. EA (adapted company).")
    cds_fr_rna = fields.Char(string="RNA (association number)")
    cds_fr_sirene_date = fields.Datetime(string="Filled from SIRENE on", readonly=True, copy=False)
    cds_fr_sirene_to_update = fields.Boolean(
        string="SIRENE update pending", copy=False, index=True,
        help="Queued for the scheduled update from SIRENE.")
    cds_fr_sirene_error = fields.Char(string="Last SIRENE update error", copy=False, readonly=True)
    @api.depends("additional_identifiers")
    def _compute_is_company(self):
        """French refinement of the standard rule (as l10n_ar, l10n_es... do): a contact that
        is its own commercial entity is a company when it has a VAT number (standard) or a
        SIREN / SIRET (associations, public bodies... often have no VAT number)."""
        super()._compute_is_company()
        for partner in self:
            if partner.is_company or partner.parent_id:
                continue
            if partner._get_additional_identifier("FR_SIREN") or partner._get_additional_identifier("FR_SIRET"):
                partner.is_company = True

    @api.depends("cds_fr_legal_form_code")
    def _compute_cds_fr_legal_form(self):
        for partner in self:
            code = partner.cds_fr_legal_form_code
            partner.cds_fr_legal_form = LEGAL_FORMS.get(code, code) if code else False

    # ------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------
    @api.model
    def _cds_fr_sirene_search(self, identifier):
        """Return the API result for a SIREN or SIRET, or None."""
        identifier = _digits(identifier)
        if len(identifier) not in (9, 14):
            raise UserError(_("Enter a SIREN (9 digits) or a SIRET (14 digits)."))
        try:
            response = requests.get(
                API_URL, params={"q": identifier, "per_page": 5, "minimal": "false"}, timeout=API_TIMEOUT,
            )
            response.raise_for_status()
            results = response.json().get("results") or []
        except requests.exceptions.RequestException as error:
            _logger.warning("SIRENE API error for %s: %s", identifier, error)
            raise UserError(_("The French government company API could not be reached: %s", error)) from error
        if len(identifier) == 14:
            for result in results:
                if (result.get("siege") or {}).get("siret") == identifier:
                    return result
                for etab in result.get("matching_etablissements") or []:
                    if etab.get("siret") == identifier:
                        return result
        for result in results:
            if result.get("siren") == identifier[:9]:
                return result
        return None

    @api.model
    def _cds_fr_sirene_text_search(self, query, limit=8):
        """Full-text search (company name, acronym, address...). Never raises: [] on error."""
        query = (query or "").strip()
        if len(query) < 3:
            return []
        try:
            response = requests.get(
                API_URL, params={"q": query, "per_page": limit, "minimal": "false"}, timeout=API_TIMEOUT,
            )
            response.raise_for_status()
            return response.json().get("results") or []
        except requests.exceptions.RequestException as error:
            _logger.warning("SIRENE API error for '%s': %s", query, error)
            return []

    @api.model
    def _cds_fr_values_from_result(self, result, siret=None):
        """Map an API result to contact values. ``siret`` selects a given establishment."""
        siege = result.get("siege") or {}
        matching = result.get("matching_etablissements") or []
        if siret:
            if siege.get("siret") == siret:
                establishment = siege
            else:
                establishment = next((e for e in matching if e.get("siret") == siret), None)
                if not establishment:
                    raise UserError(_("Establishment SIRET %s was not found in SIRENE API results.", siret))
        else:
            establishment = siege

        complements = result.get("complements") or {}
        street2 = (establishment.get("complement_adresse") or "").strip()
        cp = (establishment.get("code_postal") or "").strip()
        city = (establishment.get("libelle_commune") or "").strip()

        street = " ".join(filter(None, [
            establishment.get("numero_voie"), establishment.get("indice_repetition"),
            establishment.get("type_voie"), establishment.get("libelle_voie")])).strip()

        # Fallback ke field 'adresse' (untuk cabang sekunder yang tidak punya numero_voie/libelle_voie)
        if not street and establishment.get("adresse"):
            raw_addr = establishment.get("adresse").strip()
            if street2 and raw_addr.upper().startswith(street2.upper()):
                raw_addr = raw_addr[len(street2):].strip(" ,")
            if cp and cp in raw_addr:
                raw_addr = raw_addr.split(cp)[0].strip(" ,")
            elif city and raw_addr.upper().endswith(city.upper()):
                raw_addr = raw_addr[:-len(city)].strip(" ,")
            street = raw_addr

        legal_name = result.get("nom_raison_sociale") or result.get("nom_complet")
        name = legal_name
        if establishment is not siege:
            # Secondary establishment: its trading name (sign), not the legal entity name.
            name = (establishment.get("nom_commercial")
                    or next((e for e in establishment.get("liste_enseignes") or [] if e), None)
                    or legal_name)

        vals = {
            "name": name,
            "street": street or False,
            "street2": street2 or False,
            "zip": cp or False,
            "city": city or False,
            "country_id": self.env.ref("base.fr").id,
            "l10n_fr_siren": result.get("siren"),
            "l10n_fr_siret": establishment.get("siret") or siret or False,
            "cds_fr_ape_code": establishment.get("activite_principale") or result.get("activite_principale"),
            "cds_fr_ape_code_naf25": establishment.get("activite_principale_naf25") or result.get("activite_principale_naf25"),
            "cds_fr_legal_form_code": result.get("nature_juridique"),
            "cds_fr_creation_date": result.get("date_creation") or False,
            "cds_fr_headcount_range": (result.get("tranche_effectif_salarie")
                                       if result.get("tranche_effectif_salarie") in dict(HEADCOUNT_RANGES) else False),
            "cds_fr_headcount_year": result.get("annee_tranche_effectif_salarie") or False,
            "cds_fr_state": establishment.get("etat_administratif") or result.get("etat_administratif"),
            "cds_fr_insee_city_code": establishment.get("commune") or False,
            "cds_fr_epci": establishment.get("epci") or False,
            "cds_fr_idcc": ", ".join(establishment.get("liste_idcc") or complements.get("liste_idcc") or []) or False,
            "cds_fr_is_ess": bool(complements.get("est_ess")),
            "cds_fr_siae_type": complements.get("type_siae") or False,
            "cds_fr_rna": complements.get("identifiant_association") or False,
            "cds_fr_sirene_date": fields.Datetime.now(),
        }
        try:
            vals["partner_latitude"] = float(establishment.get("latitude"))
            vals["partner_longitude"] = float(establishment.get("longitude"))
        except (TypeError, ValueError):
            pass
        # The open API gives no VAT number: computed from the SIREN (same key as the tax office).
        vat = (result.get("tva") or [None])[0] or _fr_vat_from_siren(result.get("siren"))
        if vat:
            vals["vat"] = vat
        return vals

    def _cds_fr_keep_vat(self, vals):
        """Keep the VAT number of the contact, unless it is a French one of another SIREN."""
        self.ensure_one()
        vat = (self.vat or "").replace(" ", "").upper()
        if not vat or "vat" not in vals:
            return
        if vat.startswith("FR") and len(_digits(vat)) == 11 and _digits(vat)[2:] != _digits(vals["vat"])[2:]:
            return  # French VAT number of another SIREN: replaced by the one of the SIREN
        vals.pop("vat")

    def _cds_fr_keep_shortname(self, vals):
        """The usual name goes to the short name (CLuedoo module fal_partner_short_name)
        before the official SIRENE name replaces it."""
        self.ensure_one()
        if ("fal_shortname" in self._fields and "name" in vals and self.name
                and not self.fal_shortname and vals["name"] != self.name):
            vals["fal_shortname"] = self.name

    def _cds_fr_identifier(self):
        self.ensure_one()
        for value in (
            self.l10n_fr_siret,
            self._get_additional_identifier("FR_SIRET") if hasattr(self, "_get_additional_identifier") else False,
            self.l10n_fr_siren,
            self._get_additional_identifier("FR_SIREN") if hasattr(self, "_get_additional_identifier") else False,
        ):
            digits = _digits(value)
            if digits and len(digits) in (9, 14):
                return digits
        vat = _digits(self.vat or "")
        if (self.vat or "").upper().startswith("FR") and len(vat) == 11:
            return vat[2:]
        return False

    def action_cds_fr_fill_from_sirene(self, keep_name=False):
        """Fill the contact from the SIRENE open API (button)."""
        for partner in self:
            identifier = partner._cds_fr_identifier()
            if not identifier:
                raise UserError(_("Enter a SIREN or a SIRET first."))
            result = self._cds_fr_sirene_search(identifier)
            if not result:
                raise UserError(_("No company found in SIRENE for %s.", identifier))
            vals = self._cds_fr_values_from_result(result, siret=identifier if len(identifier) == 14 else None)
            is_secondary = len(identifier) == 14 and identifier != (result.get("siege") or {}).get("siret")
            if (keep_name or is_secondary) and partner.name:
                # An establishment keeps its own name: never renamed after the legal entity.
                vals.pop("name", None)
            partner._cds_fr_keep_vat(vals)
            partner._cds_fr_keep_shortname(vals)
            vals.update(cds_fr_sirene_to_update=False, cds_fr_sirene_error=False)
            partner.write(vals)
        return True

    # ------------------------------------------------------------------
    # Update of existing contacts (list action, scheduled action)
    # ------------------------------------------------------------------
    def _cds_fr_update_one(self):
        """Update one contact from SIRENE; never raises, returns an error message or False."""
        self.ensure_one()
        if not self._cds_fr_identifier():
            return _("No SIREN / SIRET")
        try:
            with self.env.cr.savepoint():
                self.action_cds_fr_fill_from_sirene()
        except Exception as error:  # noqa: BLE001 - written on the contact, the batch goes on
            message = str(error.args[0] if getattr(error, "args", None) else error)[:250]
            self.write({"cds_fr_sirene_error": message, "cds_fr_sirene_to_update": False})
            return message
        return False

    def action_cds_fr_update_from_sirene(self):
        """Update the selected companies from SIRENE (official name, address, VAT, APE...).

        The usual name is kept as short name. The first contacts are updated at once,
        the others are queued for the scheduled action (the open API allows 7 calls/s).
        """
        partners = self.filtered(lambda p: not p.parent_id and p._cds_fr_identifier())
        skipped = len(self) - len(partners)
        now, later = partners[:BATCH_NOW], partners[BATCH_NOW:]
        errors = 0
        for partner in now:
            errors += bool(partner._cds_fr_update_one())
            time.sleep(API_PAUSE)
        later.write({"cds_fr_sirene_to_update": True})
        if later:
            self.env.ref("cds_l10n_fr_partner_autofill.ir_cron_cds_fr_update_from_sirene")._trigger()
        message = _("%(done)s contact(s) updated from SIRENE, %(errors)s error(s).",
                    done=len(now) - errors, errors=errors)
        if later:
            message += " " + _("%(n)s more queued: the scheduled action updates them in the next minutes.",
                               n=len(later))
        if skipped:
            message += " " + _("%(n)s skipped (person or no SIREN / SIRET).", n=skipped)
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"title": _("Update from SIRENE"), "message": message, "sticky": bool(later or errors),
                       "type": "warning" if errors else "success",
                       "next": {"type": "ir.actions.client", "tag": "soft_reload"}},
        }

    @api.model
    def _cron_cds_fr_update_from_sirene(self, limit=150):
        partners = self.search([("cds_fr_sirene_to_update", "=", True)], limit=limit)
        for partner in partners:
            partner._cds_fr_update_one()
            self.env.cr.commit()  # long batch on an external API: keep what is done
            time.sleep(API_PAUSE)
        logos_left = self._cron_cds_fetch_logos()
        if logos_left or self.search_count([("cds_fr_sirene_to_update", "=", True)], limit=1):
            self.env.ref("cds_l10n_fr_partner_autofill.ir_cron_cds_fr_update_from_sirene")._trigger()

    @api.onchange("vat", "l10n_fr_siret", "l10n_fr_siren")
    def _onchange_cds_fr_autofill(self):
        """Typing a SIREN, a SIRET or a French VAT number in the identification line
        (TIN, above the address) fills the contact from SIRENE, once."""
        for partner in self:
            if partner.cds_fr_sirene_date or partner.parent_id:
                continue
            identifier = partner._cds_fr_identifier()
            if not identifier:
                continue
            try:
                result = self._cds_fr_sirene_search(identifier)
            except UserError:
                continue
            if not result:
                continue
            vals = self._cds_fr_values_from_result(result, siret=identifier if len(identifier) == 14 else None)
            if partner.name:
                vals.pop("name", None)  # keep a name already typed
            partner._cds_fr_keep_vat(vals)
            partner.update(vals)
