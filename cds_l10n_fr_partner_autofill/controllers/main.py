# -*- coding: utf-8 -*-
from odoo import http
from odoo.http import request

try:
    from odoo.http import content_disposition
except ImportError:  # Odoo 20
    from odoo.http.stream import content_disposition


class CdsFrInpiController(http.Controller):

    @http.route("/cds_l10n_fr_partner_autofill/inpi_document/<int:document_id>", type="http", auth="user")
    def inpi_document(self, document_id):
        """Stream an INPI document to the browser without storing it in Odoo."""
        document = request.env["cds.fr.partner.document"].browse(document_id).exists()
        if not document:
            raise request.not_found()
        document.check_access("read")
        content = document._cds_fr_fetch_pdf()
        return request.make_response(content, headers=[
            ("Content-Type", "application/pdf"),
            ("Content-Disposition", content_disposition(document._cds_fr_filename())),
        ])
