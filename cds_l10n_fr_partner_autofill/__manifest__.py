# -*- coding: utf-8 -*-
{
    "name": "France - Company autofill from SIREN / SIRET (API Recherche d'entreprises)",
    "version": "20.0.2.0.0",
    "summary": "Type a SIREN or a SIRET: the contact is filled from the French government open API (free, no key)",
    "description": """
Free replacement of the IAP partner autocomplete for French companies.

Enter a SIREN (9 digits) or a SIRET (14 digits) on a contact and click "Fill from SIRENE"
(or type it on a new contact): the contact is filled from
https://recherche-entreprises.api.gouv.fr (open data, no API key, no credits):

* legal name, acronym, address of the head office or of the given establishment,
  coordinates, VAT number, SIREN / SIRET (fields of l10n_fr_account),
* APE / NAF code (NAF 2008 and NAF 2025), legal form, creation date, headcount range,
  administrative status, INSEE city code, EPCI, collective agreements (IDCC),
  social economy flags (ESS, SIAE type, RNA number).

Update of existing contacts (V2):

* "Update from SIRENE" (Action menu of the contact list and form): official name, address,
  VAT number, APE... refreshed from the SIRET / SIREN; the usual name is kept as short name
  when the CLuedoo module Partner Short Name (fal_partner_short_name) is installed;
  large selections are queued and updated by a scheduled action (API limit: 7 calls/s),
* the VAT number is computed from the SIREN (the open API does not give it), also when a
  SIRET is typed; a French VAT number of another SIREN is corrected,
* "Fetch logo from website" (Action menu): the logo of the company is taken from its
  website (logo image, icons of the home page), as SIRENE gives no logo.

Also (replaces the BGE module cds_fr_zip_city_geo_api):

* city, INSEE code, EPCI, department and region from the zip code (geo.api.gouv.fr),
  with a proposal wizard when several communes share the zip code.

Options in Settings > General Settings > France - company data:

* Detailed info (France sheet, free): legal category, APE, headcount, EPCI, IDCC, ESS,
  legal status and BODACC announcements (collective proceedings, striking off, accounts filing).
* Financial info (Finance section of the France sheet, free): turnover and net result per year.
* INPI public documents (free INPI account): list and download deeds and annual accounts.
""",
    "category": "Localization",
    "author": "CLuedoo",
    "website": "https://www.cluedoo.com",
    "license": "OPL-1",
    "depends": ["l10n_fr_account", "base_setup"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/ir.access.csv",
        "wizard/city_proposal_wizard_views.xml",
        "views/res_partner_views.xml",
        "views/res_config_settings_views.xml",
        "data/cds_fr_sirene_update_data.xml",
    ],
    "installable": True,
    "application": False,
}
