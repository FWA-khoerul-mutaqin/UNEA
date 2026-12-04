# -*- coding: utf-8 -*-
import json
import logging

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

PARAM = "cds_l10n_fr_partner_autofill."
BODACC_URL = "https://bodacc-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/annonces-commerciales/records"
INPI_URL = "https://registre-national-entreprises.inpi.fr"
TIMEOUT = 20


def _cds_fr_inpi_public(document):
    """Only public, non deleted INPI documents can be downloaded."""
    deleted = document.get("deleted")
    return document.get("id") and document.get("confidentiality", "Public") == "Public"         and deleted not in (True, "True", "true")


class CdsFrPartnerFinancial(models.Model):
    _name = "cds.fr.partner.financial"
    _description = "French company - yearly financial data"
    _order = "year desc"

    partner_id = fields.Many2one("res.partner", required=True, ondelete="cascade", index=True)
    year = fields.Integer(required=True)
    currency_id = fields.Many2one("res.currency", default=lambda self: self.env.ref("base.EUR"))
    turnover = fields.Monetary(string="Turnover")
    net_result = fields.Monetary(string="Net result")
    source = fields.Char(default="API Recherche d'entreprises")


class CdsFrPartnerLegalEvent(models.Model):
    _name = "cds.fr.partner.legal.event"
    _description = "French company - legal announcement (BODACC)"
    _order = "date desc"

    partner_id = fields.Many2one("res.partner", required=True, ondelete="cascade", index=True)
    date = fields.Date()
    family = fields.Char(string="Type")
    detail = fields.Char()
    url = fields.Char(string="Link", readonly=True)


class CdsFrPartnerDocument(models.Model):
    _name = "cds.fr.partner.document"
    _description = "French company - public document filed at the INPI"
    _order = "date desc nulls last, id"

    partner_id = fields.Many2one("res.partner", required=True, ondelete="cascade", index=True)
    inpi_id = fields.Char(string="INPI id", required=True)
    kind = fields.Selection([("acte", "Deed"), ("bilan", "Annual accounts")], required=True)
    date = fields.Date(string="Filing date")
    name = fields.Char(string="Document")
    attachment_id = fields.Many2one("ir.attachment", readonly=True)

    def _cds_fr_filename(self):
        self.ensure_one()
        return f"{self.partner_id.l10n_fr_siren or ''} - {self.name or self.kind} - {self.date or ''}.pdf".strip(" -")

    def _cds_fr_fetch_pdf(self):
        """PDF bytes of the document, from the INPI."""
        self.ensure_one()
        token = self.partner_id._cds_fr_inpi_token()
        path = "actes" if self.kind == "acte" else "bilans"
        try:
            response = requests.get(f"{INPI_URL}/api/{path}/{self.inpi_id}/download",
                                    headers={"Authorization": f"Bearer {token}"}, timeout=120)
            response.raise_for_status()
        except requests.exceptions.RequestException as error:
            raise UserError(_("INPI download failed: %s", error)) from error
        return response.content

    def action_attach(self):
        """Store the PDF as an attachment of the contact (no download)."""
        for document in self.filtered(lambda d: not d.attachment_id):
            document.attachment_id = self.env["ir.attachment"].create({
                "name": document._cds_fr_filename(),
                "raw": document._cds_fr_fetch_pdf(),
                "mimetype": "application/pdf",
                "res_model": "res.partner",
                "res_id": document.partner_id.id,
            })
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "message": _("Attached to the contact."),
            "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}

    def action_download(self):
        """Download the PDF to the user's computer, without storing it in Odoo."""
        self.ensure_one()
        url = (f"/web/content/{self.attachment_id.id}?download=true" if self.attachment_id
               else f"/cds_l10n_fr_partner_autofill/inpi_document/{self.id}")
        return {"type": "ir.actions.act_url", "url": url, "target": "download"}

class ResPartner(models.Model):
    _inherit = "res.partner"

    cds_fr_financial_ids = fields.One2many("cds.fr.partner.financial", "partner_id", string="Financial data")
    cds_fr_last_turnover = fields.Float(string="Last turnover", compute="_compute_cds_fr_last_financial")
    cds_fr_last_net_result = fields.Float(string="Last net result", compute="_compute_cds_fr_last_financial")
    cds_fr_last_financial_year = fields.Integer(string="Financial year", compute="_compute_cds_fr_last_financial")
    cds_fr_legal_event_ids = fields.One2many("cds.fr.partner.legal.event", "partner_id", string="Legal announcements")
    cds_fr_legal_status = fields.Char(
        string="Legal status", readonly=True,
        help="SIRENE status completed with the last BODACC collective proceeding or striking off.")
    cds_fr_last_accounts_filing = fields.Date(string="Last accounts filing", readonly=True)
    cds_fr_document_ids = fields.One2many("cds.fr.partner.document", "partner_id", string="Public documents (INPI)")
    cds_fr_detailed_enabled = fields.Boolean(compute="_compute_cds_fr_options")
    cds_fr_financial_enabled = fields.Boolean(compute="_compute_cds_fr_options")
    cds_fr_inpi_enabled = fields.Boolean(compute="_compute_cds_fr_options")

    def _compute_cds_fr_options(self):
        params = self.env["ir.config_parameter"].sudo()
        detailed = bool(params.get_bool(PARAM + "detailed_info"))
        financial = bool(params.get_bool(PARAM + "financial_data"))
        inpi = bool(params.get_bool(PARAM + "inpi_documents"))
        for partner in self:
            partner.cds_fr_detailed_enabled = detailed
            partner.cds_fr_financial_enabled = detailed and financial
            partner.cds_fr_inpi_enabled = inpi

    @api.depends("cds_fr_financial_ids.year")
    def _compute_cds_fr_last_financial(self):
        for partner in self:
            last = partner.cds_fr_financial_ids.sorted("year", reverse=True)[:1]
            partner.cds_fr_last_turnover = last.turnover
            partner.cds_fr_last_net_result = last.net_result
            partner.cds_fr_last_financial_year = last.year

    # ------------------------------------------------------------------
    # Free financial data (API Recherche d'entreprises), added to the SIRENE autofill
    # ------------------------------------------------------------------
    @api.model
    def _cds_fr_values_from_result(self, result, siret=None):
        vals = super()._cds_fr_values_from_result(result, siret=siret)
        if self.env["ir.config_parameter"].sudo().get_bool(PARAM + "financial_data"):
            lines = []
            for year, data in sorted((result.get("finances") or {}).items(), reverse=True):
                if not str(year).isdigit():
                    continue
                lines.append((0, 0, {
                    "year": int(year),
                    "turnover": (data or {}).get("ca") or 0.0,
                    "net_result": (data or {}).get("resultat_net") or 0.0,
                }))
            if lines:
                vals["cds_fr_financial_ids"] = [(5, 0, 0)] + lines
        return vals

    def action_cds_fr_fill_from_sirene(self, keep_name=False):
        res = super().action_cds_fr_fill_from_sirene(keep_name=keep_name)
        if self.env["ir.config_parameter"].sudo().get_bool(PARAM + "detailed_info"):
            self.action_cds_fr_refresh_legal_status()
        return res

    # ------------------------------------------------------------------
    # Legal status (BODACC, free)
    # ------------------------------------------------------------------
    def action_cds_fr_refresh_legal_status(self):
        for partner in self:
            siren = partner.l10n_fr_siren
            if not siren:
                continue
            try:
                response = requests.get(BODACC_URL, params={
                    "where": f'registre like "%{siren}%"',
                    "order_by": "dateparution desc",
                    "limit": 50,
                    "select": "dateparution,familleavis_lib,typeavis_lib,jugement,url_complete",
                }, timeout=TIMEOUT)
                response.raise_for_status()
                records = response.json().get("results") or []
            except requests.exceptions.RequestException as error:
                _logger.warning("BODACC error for %s: %s", siren, error)
                raise UserError(_("BODACC could not be reached: %s", error)) from error
            events, status, last_accounts = [(5, 0, 0)], False, False
            for record in records:
                family = record.get("familleavis_lib") or ""
                judgement = record.get("jugement")
                if isinstance(judgement, str):
                    try:
                        judgement = json.loads(judgement)
                    except ValueError:
                        judgement = {}
                detail = (judgement or {}).get("nature") or record.get("typeavis_lib") or ""
                events.append((0, 0, {
                    "date": record.get("dateparution"), "family": family,
                    "detail": detail[:250], "url": record.get("url_complete"),
                }))
                lowered = family.lower()
                if not status and ("collective" in lowered or "radiation" in lowered):
                    status = f"{family} ({record.get('dateparution')})" + (f" - {detail}" if detail else "")
                if not last_accounts and "comptes" in lowered:
                    last_accounts = record.get("dateparution")
            sirene = dict(self._fields["cds_fr_state"].selection).get(partner.cds_fr_state) if partner.cds_fr_state else False
            partner.write({
                "cds_fr_legal_event_ids": events,
                "cds_fr_legal_status": status or (_("%s - no collective proceeding in BODACC", sirene) if sirene else False),
                "cds_fr_last_accounts_filing": last_accounts,
            })
        return True

    # ------------------------------------------------------------------
    # INPI public documents (account required)
    # ------------------------------------------------------------------
    @api.model
    def _cds_fr_inpi_token(self):
        params = self.env["ir.config_parameter"].sudo()
        if not params.get_bool(PARAM + "inpi_documents"):
            raise UserError(_("Enable 'INPI public documents' in the settings first."))
        username, password = params.get_str(PARAM + "inpi_username"), params.get_str(PARAM + "inpi_password")
        if not username or not password:
            raise UserError(_("Set the INPI login and password in the settings."))
        try:
            response = requests.post(f"{INPI_URL}/api/sso/login",
                                     json={"username": username.strip(), "password": password.strip()},
                                     timeout=TIMEOUT)
        except requests.exceptions.RequestException as error:
            raise UserError(_("INPI could not be reached: %s", error)) from error
        if response.status_code in (401, 403):
            try:
                message = response.json().get("message") or response.reason
            except ValueError:
                message = response.reason
            raise UserError(_(
                "INPI login refused (%(message)s). "
                "Check the login / password in the settings, and that this data.inpi.fr account "
                "has been granted access to the RNE API (request it on data.inpi.fr, "
                "'Accès API' / 'Demande d'accès au RNE').", message=message))
        try:
            response.raise_for_status()
            token = response.json().get("token")
        except (requests.exceptions.RequestException, ValueError) as error:
            raise UserError(_("INPI login failed: %s", error)) from error
        if not token:
            raise UserError(_("INPI login failed: no token returned."))
        return token

    def action_cds_fr_fetch_inpi_documents(self):
        """List the deeds and annual accounts filed at the INPI (PDFs are downloaded on demand)."""
        token = self._cds_fr_inpi_token()
        for partner in self:
            if not partner.l10n_fr_siren:
                raise UserError(_("%s has no SIREN.", partner.display_name))
            try:
                response = requests.get(f"{INPI_URL}/api/companies/{partner.l10n_fr_siren}/attachments",
                                        headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
                response.raise_for_status()
                data = response.json()
            except (requests.exceptions.RequestException, ValueError) as error:
                raise UserError(_("INPI request failed: %s", error)) from error
            existing = {(d.kind, d.inpi_id) for d in partner.cds_fr_document_ids}
            new = []
            for acte in data.get("actes") or []:
                if not _cds_fr_inpi_public(acte) or ("acte", str(acte.get("id"))) in existing:
                    continue
                types = ", ".join(t.get("typeActe", "") for t in acte.get("typeRdd") or [] if t.get("typeActe"))
                label = types or (acte.get("nomDocument") or "").replace("_", " ") or acte.get("libelle")
                new.append((0, 0, {"kind": "acte", "inpi_id": str(acte.get("id")),
                                   "date": acte.get("dateDepot"), "name": label or _("Deed")}))
            for bilan in data.get("bilans") or []:
                if not _cds_fr_inpi_public(bilan) or ("bilan", str(bilan.get("id"))) in existing:
                    continue
                new.append((0, 0, {"kind": "bilan", "inpi_id": str(bilan.get("id")),
                                   "date": bilan.get("dateDepot"),
                                   "name": _("Annual accounts %s", bilan.get("dateCloture") or "")}))
            if new:
                partner.cds_fr_document_ids = new
        return True
