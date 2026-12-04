# -*- coding: utf-8 -*-
"""City / EPCI from the zip code (geo.api.gouv.fr).

Replaces the BGE module cds_fr_zip_city_geo_api: same action name
(action_suggest_city_from_zip) and same proposal wizard, plus the INSEE city
code, the EPCI (intercommunality), the department and the region.
"""
import logging

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

GEO_API_URL = "https://geo.api.gouv.fr/communes"
GEO_FIELDS = "nom,code,codesPostaux,epci,departement,region"


def _cds_fr_commune_code(insee_code):
    """SIRENE gives the arrondissement code for Paris, Lyon and Marseille (75108, 69383, 13208...);
    geo.api.gouv.fr only knows the commune (75056, 69123, 13055)."""
    code = insee_code or ""
    if code.startswith("751") and code[3:].isdigit() and 101 <= int(code[2:]) <= 120:
        return "75056"
    if code.startswith("6938") and code[4:].isdigit() and 1 <= int(code[4:]) <= 9:
        return "69123"
    if code.startswith("132") and code[3:].isdigit() and 1 <= int(code[3:]) <= 16:
        return "13055"
    return code


class ResPartner(models.Model):
    _inherit = "res.partner"

    cds_fr_epci_name = fields.Char(string="EPCI")
    cds_fr_department = fields.Char(string="Department")
    cds_fr_region = fields.Char(string="Region (INSEE)")

    # ------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------
    @api.model
    def _cds_fr_geo_get(self, params, raise_error=True):
        try:
            response = requests.get(GEO_API_URL, params=dict(params, fields=GEO_FIELDS, format="json"), timeout=20)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as error:
            _logger.warning("geo.api.gouv.fr error for %s: %s", params, error)
            if raise_error:
                raise UserError(_("Could not reach geo.api.gouv.fr: %s", error)) from error
            return []

    @api.model
    def _cds_fr_geo_values(self, commune):
        epci = commune.get("epci") or {}
        return {
            "city": commune.get("nom"),
            "cds_fr_insee_city_code": commune.get("code"),
            "cds_fr_epci": epci.get("code") or False,
            "cds_fr_epci_name": epci.get("nom") or False,
            "cds_fr_department": " - ".join(filter(None, [
                (commune.get("departement") or {}).get("code"), (commune.get("departement") or {}).get("nom")])) or False,
            "cds_fr_region": (commune.get("region") or {}).get("nom") or False,
        }

    @api.model
    def _cds_fr_geo_by_insee(self, insee_code):
        """Commune (with EPCI) from its INSEE code, or {}."""
        if not insee_code:
            return {}
        result = self._cds_fr_geo_get({"code": _cds_fr_commune_code(insee_code)}, raise_error=False)
        return result[0] if result else {}

    def _cds_fr_partner_in_france(self):
        self.ensure_one()
        return not self.country_id or self.country_id.code == "FR"

    # ------------------------------------------------------------------
    # Zip code -> city (BGE behaviour) + EPCI
    # ------------------------------------------------------------------
    def action_suggest_city_from_zip(self):
        """Fill the city from the zip code; propose the communes when several share it."""
        self.ensure_one()
        if not self._cds_fr_partner_in_france():
            raise UserError(_("City suggestion from zip code is only available for France."))
        if not self.zip:
            raise UserError(_("Please set a zip code first."))
        communes = self._cds_fr_geo_get({"codePostal": self.zip.strip()})
        if not communes:
            raise UserError(_("No city found on geo.api.gouv.fr for zip code %s.", self.zip))
        if len(communes) == 1:
            self.write(self._cds_fr_geo_values(communes[0]))
            return True
        wizard = self.env["cds.fr.city.proposal.wizard"].create({
            "partner_id": self.id,
            "zip": self.zip,
            "line_ids": [(0, 0, {
                "name": c.get("nom"),
                "insee_code": c.get("code"),
                "epci_code": (c.get("epci") or {}).get("code"),
                "epci_name": (c.get("epci") or {}).get("nom"),
            }) for c in communes],
        })
        return {
            "type": "ir.actions.act_window",
            "name": _("Select City"),
            "res_model": "cds.fr.city.proposal.wizard",
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }

    @api.onchange("zip")
    def _onchange_cds_fr_zip(self):
        """A French zip code matching a single commune fills city + EPCI directly."""
        for partner in self:
            if not partner.zip or not partner._cds_fr_partner_in_france() or len(partner.zip.strip()) != 5:
                continue
            communes = self._cds_fr_geo_get({"codePostal": partner.zip.strip()}, raise_error=False)
            if len(communes) == 1:
                partner.update(self._cds_fr_geo_values(communes[0]))

    # ------------------------------------------------------------------
    # SIRENE autofill: complete the EPCI name / department / region
    # ------------------------------------------------------------------
    @api.model
    def _cds_fr_values_from_result(self, result, siret=None):
        vals = super()._cds_fr_values_from_result(result, siret=siret)
        commune = self._cds_fr_geo_by_insee(vals.get("cds_fr_insee_city_code"))
        if commune:
            geo = self._cds_fr_geo_values(commune)
            geo.pop("city", None)  # keep the SIRENE spelling of the city
            geo.pop("cds_fr_insee_city_code", None)  # keep the SIRENE code (arrondissement)
            vals.update({k: v for k, v in geo.items() if v})
        return vals
