# -*- coding: utf-8 -*-
"""Logo of a company fetched from its website (not given by SIRENE)."""
import base64
import io
import logging
import re
import time
from urllib.parse import urljoin, urlparse

import requests
from lxml import html as lxml_html

from odoo import _, api, fields, models

try:  # Odoo 20: binary fields take raw bytes wrapped in BinaryBytes
    from odoo.tools.binary import BinaryBytes
except ImportError:  # Odoo 19: base64
    BinaryBytes = None

_logger = logging.getLogger(__name__)

LOGO_TIMEOUT = 8
LOGO_BATCH_NOW = 15
LOGO_MAX_BYTES = 3 * 1024 * 1024
LOGO_MIN_SIZE = 48
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; Odoo company logo)"}


class ResPartner(models.Model):
    _inherit = "res.partner"

    cds_logo_to_fetch = fields.Boolean(string="Logo fetch pending", copy=False, index=True)
    cds_logo_source = fields.Char(string="Logo source", copy=False, readonly=True,
                                  help="Web address the logo was taken from.")

    # ------------------------------------------------------------------
    @api.model
    def _cds_logo_candidates(self, page_url, content):
        """Image addresses of a home page, the most likely logo first."""
        try:
            tree = lxml_html.fromstring(content)
        except (ValueError, lxml_html.etree.ParserError):
            return []
        found = []

        def add(url, score):
            if url and not url.startswith("data:"):
                found.append((score, urljoin(page_url, url.strip())))

        def in_header(node):
            for ancestor in node.iterancestors():
                marks = " ".join(filter(None, [ancestor.tag if isinstance(ancestor.tag, str) else "",
                                               ancestor.get("class"), ancestor.get("id"), ancestor.get("role")])).lower()
                if re.search(r"(header|nav|navbar|banner|brand|site-logo|masthead)", marks):
                    return True
            return False

        for img in tree.xpath("//img"):
            attrs = " ".join(filter(None, [img.get("class"), img.get("id"), img.get("alt"), img.get("src")])).lower()
            src = img.get("src") or img.get("data-src") or img.get("data-lazy-src")
            header = in_header(img)
            if "logo" in attrs and header:
                add(src, 1)
            elif header and img.getparent() is not None and (img.getparent().get("href") or "").rstrip("/") in ("", "/", page_url.rstrip("/")):
                add(src, 1.5)  # image linking to the home page in the header
            elif "logo" in attrs:
                add(src, 3)
        for meta in tree.xpath("//meta[@property='og:logo' or @itemprop='logo']"):
            add(meta.get("content"), 0)
        for link in tree.xpath("//link[contains(@rel, 'apple-touch-icon')]"):
            add(link.get("href"), 2)
        for meta in tree.xpath("//meta[@property='og:image']"):
            add(meta.get("content"), 4)
        for link in tree.xpath("//link[contains(@rel, 'icon')]"):
            add(link.get("href"), 5)
        seen, result = set(), []
        for _score, url in sorted(found, key=lambda x: x[0]):
            if url not in seen and not urlparse(url).path.lower().endswith(".svg"):
                seen.add(url)
                result.append(url)
        return result[:6]

    @api.model
    def _cds_logo_download(self, url):
        """Image bytes if the address is a usable raster image, else None."""
        try:
            response = requests.get(url, headers=HEADERS, timeout=LOGO_TIMEOUT, stream=True)
            response.raise_for_status()
            data = response.raw.read(LOGO_MAX_BYTES + 1, decode_content=True)
        except (requests.exceptions.RequestException, OSError):
            return None
        if not data or len(data) > LOGO_MAX_BYTES:
            return None
        try:
            from PIL import Image
            image = Image.open(io.BytesIO(data))
            if min(image.size) < LOGO_MIN_SIZE:
                return None
            if image.format not in ("PNG", "JPEG", "GIF", "WEBP", "ICO"):
                return None
            if image.format in ("ICO", "WEBP", "GIF"):
                output = io.BytesIO()
                image.convert("RGBA").save(output, format="PNG")
                data = output.getvalue()
        except Exception:  # noqa: BLE001 - not an image
            return None
        return data

    def _cds_fetch_logo_one(self):
        """Fetch the logo of the contact from its website; returns True when set."""
        self.ensure_one()
        website = (self.website or "").strip()
        if not website:
            return False
        if not re.match(r"^https?://", website):
            website = "https://" + website
        try:
            response = requests.get(website, headers=HEADERS, timeout=LOGO_TIMEOUT)
            response.raise_for_status()
        except requests.exceptions.RequestException as error:
            _logger.info("Logo of %s: website not reachable (%s)", self.display_name, error)
            return False
        for url in self._cds_logo_candidates(response.url, response.content):
            data = self._cds_logo_download(url)
            if data:
                image = BinaryBytes(data) if BinaryBytes else base64.b64encode(data)
                self.write({"image_1920": image, "cds_logo_source": url})
                return True
        return False

    def action_cds_fetch_logo(self):
        """Fetch the logo of the selected companies from their website (contacts without logo)."""
        partners = self.filtered(lambda p: p.website and not p.image_1920 and not p.parent_id)
        now, later = partners[:LOGO_BATCH_NOW], partners[LOGO_BATCH_NOW:]
        done = 0
        for partner in now:
            done += bool(partner._cds_fetch_logo_one())
        (now | later).write({"cds_logo_to_fetch": False})
        later.write({"cds_logo_to_fetch": True})
        if later:
            self.env.ref("cds_l10n_fr_partner_autofill.ir_cron_cds_fr_update_from_sirene")._trigger()
        message = _("%(done)s logo(s) found out of %(n)s contact(s).", done=done, n=len(now))
        if later:
            message += " " + _("%(n)s more queued for the scheduled action.", n=len(later))
        skipped = len(self) - len(partners)
        if skipped:
            message += " " + _("%(n)s skipped (no website or logo already set).", n=skipped)
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"title": _("Logos from websites"), "message": message, "sticky": bool(later),
                       "type": "success", "next": {"type": "ir.actions.client", "tag": "soft_reload"}},
        }

    @api.model
    def _cron_cds_fetch_logos(self, limit=60):
        partners = self.search([("cds_logo_to_fetch", "=", True)], limit=limit)
        for partner in partners:
            try:
                partner._cds_fetch_logo_one()
            except Exception as error:  # noqa: BLE001 - one bad website must not stop the batch
                _logger.info("Logo of %s: %s", partner.display_name, error)
            partner.cds_logo_to_fetch = False
            self.env.cr.commit()  # long batch on external websites: keep what is done
            time.sleep(0.2)
        return bool(self.search_count([("cds_logo_to_fetch", "=", True)], limit=1))
