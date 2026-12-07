import base64
import io
import zipfile
from odoo import http
from odoo.http import content_disposition, request


class FedexCodeController(http.Controller):
    @http.route("/fedex_repository/code/download/<int:repo_id>", type="http", auth="user", methods=["GET"])
    def download_repo_zip(self, repo_id, **kwargs):
        repo = request.env["fedex.code.repo"].browse(repo_id).exists()
        if not repo:
            return request.not_found()
        repo.check_access("read")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in repo.file_ids:
                if f.is_text:
                    zf.writestr(f.path, (f.text_content or "").encode("utf-8"))
                elif f.binary_content:
                    zf.writestr(f.path, base64.b64decode(f.binary_content))
        buf.seek(0)
        safe_name = (repo.name or "repository").replace(" ", "_")
        return request.make_response(
            buf.read(),
            headers=[
                ("Content-Type", "application/zip"),
                ("Content-Disposition", content_disposition(f"{safe_name}.zip")),
            ],
        )

    @http.route("/fedex_repository/code/file/<int:file_id>", type="http", auth="user", methods=["GET"])
    def download_code_file(self, file_id, **kwargs):
        file_rec = request.env["fedex.code.file"].browse(file_id).exists()
        if not file_rec:
            return request.not_found()
        file_rec.check_access("read")
        if file_rec.is_text:
            payload = (file_rec.text_content or "").encode("utf-8")
            ctype = "text/plain; charset=utf-8"
        elif file_rec.binary_content:
            payload = base64.b64decode(file_rec.binary_content)
            ctype = "application/octet-stream"
        else:
            payload = b""
            ctype = "application/octet-stream"
        return request.make_response(
            payload,
            headers=[
                ("Content-Type", ctype),
                ("Content-Disposition", content_disposition(file_rec.filename)),
            ],
        )
