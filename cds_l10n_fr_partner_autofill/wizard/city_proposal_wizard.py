# -*- coding: utf-8 -*-
# Same models as the BGE module cds_fr_zip_city_geo_api, which this module replaces.
from odoo import fields, models


class CdsFrCityProposalWizard(models.TransientModel):
    _name = "cds.fr.city.proposal.wizard"
    _description = "France City Proposal from Zip Code (geo.api.gouv.fr)"

    partner_id = fields.Many2one("res.partner", required=True)
    zip = fields.Char(string="Zip Code", readonly=True)
    line_ids = fields.One2many("cds.fr.city.proposal.wizard.line", "wizard_id", string="City Proposals")


class CdsFrCityProposalWizardLine(models.TransientModel):
    _name = "cds.fr.city.proposal.wizard.line"
    _description = "France City Proposal Line"

    wizard_id = fields.Many2one("cds.fr.city.proposal.wizard", required=True, ondelete="cascade")
    name = fields.Char(string="City")
    insee_code = fields.Char(string="INSEE Code")
    epci_code = fields.Char(string="EPCI code")
    epci_name = fields.Char(string="EPCI")

    def action_select(self):
        self.ensure_one()
        partner = self.wizard_id.partner_id
        commune = partner._cds_fr_geo_by_insee(self.insee_code)
        vals = partner._cds_fr_geo_values(commune) if commune else {
            "city": self.name, "cds_fr_insee_city_code": self.insee_code,
            "cds_fr_epci": self.epci_code, "cds_fr_epci_name": self.epci_name,
        }
        vals["city"] = self.name
        partner.write(vals)
        return {"type": "ir.actions.act_window_close"}
