"""PDF rendering with xhtml2pdf: output, email attachments, and what may be loaded."""

import os
import tempfile

from django.test import SimpleTestCase, override_settings

from base.methods import PDF_REFUSED_URI as REFUSED
from base.methods import html_to_pdf, pdf_attachment, pdf_link_callback, template_pdf


class HtmlToPdfTests(SimpleTestCase):
    def test_renders_a_pdf(self):
        pdf = html_to_pdf("<h1>Offer letter</h1><p>Welcome aboard.</p>")
        self.assertTrue(pdf.startswith(b"%PDF-"))

    def test_non_latin_text_does_not_fail(self):
        pdf = html_to_pdf("<p>Salary: ₹50,000 — «confirmed»</p>")
        self.assertTrue(pdf.startswith(b"%PDF-"))


class TemplatePdfTests(SimpleTestCase):
    def test_returns_an_inline_pdf_response(self):
        response = template_pdf(
            "<table><tr><td>Basic</td><td>50000</td></tr></table>",
            html=True,
            filename="Document",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("Document", response["Content-Disposition"])
        self.assertTrue(response.content.startswith(b"%PDF-"))

    def test_bootstrap_classes_in_a_mail_template_do_not_break_rendering(self):
        # The pdfkit version pulled Bootstrap from a CDN; templates written
        # for it still carry its class names.
        response = template_pdf(
            '<div class="container"><p class="text-center fw-bold">Hello</p></div>',
            html=True,
        )
        self.assertEqual(response.status_code, 200)


class PdfAttachmentTests(SimpleTestCase):
    def test_attachment_tuple_for_an_email(self):
        name, content, mimetype = pdf_attachment("<p>Dear candidate</p>")
        self.assertEqual(name, "Document.pdf")
        self.assertEqual(mimetype, "application/pdf")
        self.assertTrue(content.startswith(b"%PDF-"))

    def test_refused_body_gives_no_attachment(self):
        # Previously the 400 response's text was attached as "Document".
        self.assertIsNone(pdf_attachment("<script>alert(1)</script>"))


class PdfLinkCallbackTests(SimpleTestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.media = os.path.join(self.root, "media")
        os.makedirs(os.path.join(self.media, "company"))
        self.logo = os.path.join(self.media, "company", "logo.png")
        with open(self.logo, "wb") as handle:
            handle.write(b"png")
        with open(os.path.join(self.root, "secret.txt"), "w") as handle:
            handle.write("secret")
        settings = override_settings(
            MEDIA_URL="/media/",
            MEDIA_ROOT=self.media,
            STATIC_URL="/static/",
            STATIC_ROOT=os.path.join(self.root, "staticfiles"),
        )
        settings.enable()
        self.addCleanup(settings.disable)

    def test_media_url_becomes_a_file_on_disk(self):
        self.assertEqual(
            pdf_link_callback("/media/company/logo.png"), os.path.realpath(self.logo)
        )

    def test_media_url_cannot_escape_the_media_folder(self):
        self.assertEqual(pdf_link_callback("/media/../secret.txt"), REFUSED)

    def test_missing_media_file_is_dropped(self):
        self.assertEqual(pdf_link_callback("/media/company/missing.png"), REFUSED)

    def test_remote_image_url_is_not_fetched(self):
        # A hostname can resolve to an internal address, so nothing is fetched.
        for url in (
            "https://cdn.example.com/logo.png",
            "http://metadata.internal.example/latest/meta-data/",
        ):
            self.assertEqual(pdf_link_callback(url), REFUSED, url)

    def test_absolute_media_url_is_read_from_disk(self):
        # Templates that build "<protocol>://<host>/media/..." still get the file.
        self.assertEqual(
            pdf_link_callback("https://hr.example.com/media/company/logo.png?v=2"),
            os.path.realpath(self.logo),
        )

    def test_absolute_url_cannot_escape_the_media_folder(self):
        self.assertEqual(
            pdf_link_callback("https://hr.example.com/media/../secret.txt"), REFUSED
        )

    def test_data_uri_is_allowed(self):
        uri = "data:image/png;base64,iVBORw0KGgo="
        self.assertEqual(pdf_link_callback(uri), uri)

    def test_internal_addresses_are_refused(self):
        for uri in (
            "http://169.254.169.254/latest/meta-data/",  # cloud metadata
            "http://127.0.0.1:8001/",
            "http://localhost/",
            "http://10.0.0.5/",
            "http://[::1]/",
        ):
            self.assertEqual(pdf_link_callback(uri), REFUSED, uri)

    def test_local_file_and_other_schemes_are_refused(self):
        for uri in ("file:///etc/passwd", "/etc/passwd", "ftp://example.com/x"):
            self.assertEqual(pdf_link_callback(uri), REFUSED, uri)

    def test_null_byte_is_refused_not_raised(self):
        self.assertEqual(pdf_link_callback("/media/a%00b.png"), REFUSED)


class PdfRenderingLoadsNothingRefusedTests(SimpleTestCase):
    """
    The callback's answer is only half of it: xhtml2pdf treats an empty answer
    as "no opinion" and loads the original URI itself. These render a real
    PDF and check what xhtml2pdf then did.
    """

    @staticmethod
    def _png(width):
        from io import BytesIO

        from PIL import Image

        buf = BytesIO()
        Image.new("RGB", (width, width), (200, 30, 30)).save(buf, format="PNG")
        return buf.getvalue()

    def test_a_remote_image_is_not_fetched(self):
        from unittest.mock import patch

        with (
            patch("http.client.HTTPConnection") as http,
            patch("http.client.HTTPSConnection") as https,
        ):
            pdf = html_to_pdf(
                '<img src="http://169.254.169.254/latest/meta-data/x.png" />'
                '<img src="https://cdn.example.com/logo.png" />'
            )
        self.assertTrue(pdf.startswith(b"%PDF-"))
        http.assert_not_called()
        https.assert_not_called()

    def test_a_file_outside_media_is_not_read(self):
        # A 37 x 37 image only the original path could have produced.
        outside = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        self.addCleanup(os.remove, outside.name)
        outside.write(self._png(37))
        outside.close()
        pdf = html_to_pdf(f'<img src="{outside.name}" />')
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertNotIn(b"/Width 37", pdf)


class ApiPayslipPdfFormatTests(SimpleTestCase):
    def test_format_pdf_is_a_registered_format(self):
        # DRF answers 404 for "?format=pdf" unless a renderer has that name,
        # which made the PDF branch of this view unreachable.
        from horilla_api.api_views.payroll.views import PayslipPDFAPIView

        formats = {renderer.format for renderer in PayslipPDFAPIView.renderer_classes}
        self.assertIn("pdf", formats)
        self.assertIn("json", formats)

    def test_renderer_passes_pdf_bytes_through_and_serialises_errors(self):
        from horilla_api.api_views.payroll.views import PayslipPDFRenderer

        renderer = PayslipPDFRenderer()
        self.assertEqual(renderer.render(b"%PDF-1.4"), b"%PDF-1.4")
        self.assertEqual(renderer.render({"detail": "failed"}), b'{"detail": "failed"}')
