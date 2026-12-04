# -*- coding: utf-8 -*-
from odoo import fields, models

PARAM = "cds_l10n_fr_partner_autofill."


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    cds_fr_detailed_info = fields.Boolean(
        string="Detailed info (France sheet)",
        config_parameter=PARAM + "detailed_info",
        help="France sheet on the contact: legal category, APE, creation date, headcount range, "
             "EPCI, collective agreements, social economy, and legal status from the BODACC "
             "(collective proceedings, striking off, accounts filing). Free.",
    )
    cds_fr_financial_data = fields.Boolean(
        string="Financial info",
        config_parameter=PARAM + "financial_data",
        help="Finance section of the France sheet: turnover and net result per year "
             "(API Recherche d'entreprises, companies publishing their accounts). Free.",
    )
    cds_fr_inpi_documents = fields.Boolean(
        string="INPI public documents",
        config_parameter=PARAM + "inpi_documents",
        help="List and download the public documents filed at the INPI (deeds, annual accounts). "
             "Requires a free account on data.inpi.fr.",
    )
    cds_fr_inpi_username = fields.Char(string="INPI login", config_parameter=PARAM + "inpi_username")
    cds_fr_inpi_password = fields.Char(string="INPI password", config_parameter=PARAM + "inpi_password")
