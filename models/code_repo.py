import base64
import binascii
import io
import json
import os
import posixpath
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile

from odoo import api, fields, models
from odoo.exceptions import UserError

TEXT_EXTENSIONS = {
    "py", "ipynb", "md", "markdown", "txt", "json", "csv", "tsv", "js", "jsx",
    "ts", "tsx", "xml", "html", "htm", "css", "scss", "sass", "yml", "yaml",
    "toml", "ini", "cfg", "conf", "sh", "bash", "bat", "ps1", "sql", "r",
    "rmd", "java", "c", "cpp", "h", "hpp", "go", "rs", "php", "rb", "env",
    "gitignore", "gitattributes", "editorconfig",
}
TEXT_FILENAMES = {"readme", "license", "makefile", "dockerfile", "procfile", ".gitignore", ".editorconfig"}
IGNORED_PARTS = {"__macosx", ".git", "node_modules", "__pycache__", ".ipynb_checkpoints"}
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_FILES = 500


class FedexCodeRepo(models.Model):
    _name = "fedex.code.repo"
    _description = "Code Repository"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "write_date desc, id desc"

    name = fields.Char(required=True, tracking=True)
    project_id = fields.Many2one("fedex.project", required=True, ondelete="cascade", index=True, tracking=True)
    partner_id = fields.Many2one(
        "res.partner",
        string="Contributor",
        index=True,
        domain="['|', '|', ('is_student', '=', True), ('is_faculty', '=', True), ('is_staff', '=', True)]",
    )
    source_type = fields.Selection(
        [("zip", "Folder / ZIP Upload"), ("git", "Git / GitHub Repository")],
        default="zip",
        required=True,
        tracking=True,
    )
    archive_file = fields.Binary(string="Code Archive (.zip)", attachment=True)
    archive_filename = fields.Char(string="Archive Filename")
    repo_url = fields.Char(string="Git / GitHub URL", help="Public GitHub or Git URL, e.g. https://github.com/owner/repo")
    branch = fields.Char(default="main", required=True)
    commit_sha = fields.Char(string="Snapshot / Ref", readonly=True)
    last_synced = fields.Datetime(readonly=True)
    description = fields.Text(string="Notes")
    file_ids = fields.One2many("fedex.code.file", "repo_id", string="Files")
    file_count = fields.Integer(compute="_compute_repo_stats", store=True)
    total_size_kb = fields.Float(compute="_compute_repo_stats", store=True, digits=(10, 1))
    explorer_state = fields.Char(compute="_compute_explorer_state")

    @api.depends("file_ids", "file_ids.size_bytes")
    def _compute_repo_stats(self):
        for rec in self:
            rec.file_count = len(rec.file_ids)
            rec.total_size_kb = round(sum(rec.file_ids.mapped("size_bytes")) / 1024.0, 1)

    @api.depends("file_count", "last_synced", "branch")
    def _compute_explorer_state(self):
        for rec in self:
            rec.explorer_state = f"{rec.id}:{rec.file_count}:{rec.last_synced or ''}:{rec.branch}"

    @api.onchange("archive_filename")
    def _onchange_archive_filename(self):
        if self.archive_filename and not self.name:
            base = os.path.splitext(os.path.basename(self.archive_filename))[0]
            self.name = base or "Code Repository"

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        for rec in recs:
            if rec.source_type == "zip" and rec.archive_file:
                rec.action_extract_zip()
        return recs

    def write(self, vals):
        res = super().write(vals)
        if "archive_file" in vals and vals.get("archive_file"):
            for rec in self:
                if rec.source_type == "zip":
                    rec.action_extract_zip()
        return res

    @staticmethod
    def _is_text_file(filename, raw_bytes):
        lower = filename.lower()
        ext = os.path.splitext(lower)[1].lstrip(".")
        if ext in TEXT_EXTENSIONS or lower in TEXT_FILENAMES:
            return True
        if b"\x00" in raw_bytes[:4096]:
            return False
        try:
            raw_bytes[:4096].decode("utf-8")
            return True
        except UnicodeDecodeError:
            return False

    @staticmethod
    def _strip_single_root(entries):
        top_dirs = {p.split("/", 1)[0] for p, _ in entries if "/" in p}
        has_root_file = any("/" not in p for p, _ in entries)
        if not has_root_file and len(top_dirs) == 1:
            prefix = next(iter(top_dirs)) + "/"
            return [(p[len(prefix):], data) for p, data in entries if len(p) > len(prefix)]
        return entries

    def _extract_zip_bytes(self, raw_bytes, snapshot_label="zip"):
        self.ensure_one()
        buf = io.BytesIO(raw_bytes)
        if not zipfile.is_zipfile(buf):
            raise UserError("The uploaded file is not a valid ZIP archive.")
        buf.seek(0)
        entries = []
        with zipfile.ZipFile(buf, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                norm = posixpath.normpath(info.filename.replace("\\", "/")).lstrip("/")
                if not norm or norm.startswith("../") or "/../" in norm:
                    continue
                parts = [p for p in norm.split("/") if p]
                if not parts or any(part.lower() in IGNORED_PARTS or part == ".DS_Store" for part in parts):
                    continue
                if info.file_size > MAX_FILE_BYTES:
                    continue
                with zf.open(info, "r") as fh:
                    data = fh.read(MAX_FILE_BYTES + 1)
                    if len(data) > MAX_FILE_BYTES:
                        continue
                entries.append(("/".join(parts), data))
                if len(entries) >= MAX_FILES:
                    break
        if not entries:
            raise UserError("The archive did not contain any supported source files.")
        entries = self._strip_single_root(entries)
        file_vals = []
        for rel_path, data in entries:
            folder_path, _, filename = rel_path.rpartition("/")
            ext = os.path.splitext(filename.lower())[1].lstrip(".")
            is_text = self._is_text_file(filename, data)
            text_content = False
            line_count = 0
            binary_content = False
            if is_text:
                try:
                    text_content = data.decode("utf-8")
                except UnicodeDecodeError:
                    text_content = data.decode("latin-1", errors="replace")
                line_count = text_content.count("\n") + (1 if text_content else 0)
            else:
                binary_content = base64.b64encode(data)
            file_vals.append({
                "repo_id": self.id,
                "path": rel_path,
                "folder_path": folder_path,
                "filename": filename,
                "extension": ext,
                "is_text": is_text,
                "text_content": text_content,
                "binary_content": binary_content,
                "size_bytes": len(data),
                "line_count": line_count,
            })
        self.file_ids.unlink()
        self.env["fedex.code.file"].create(file_vals)
        self.write({
            "last_synced": fields.Datetime.now(),
            "commit_sha": snapshot_label,
        })
        return True

    def action_extract_zip(self):
        for rec in self:
            if not rec.archive_file:
                raise UserError("Please upload a .zip archive first.")
            try:
                raw = base64.b64decode(rec.archive_file)
            except (binascii.Error, ValueError) as exc:
                raise UserError("Invalid archive file encoding.") from exc
            rec._extract_zip_bytes(raw, snapshot_label=rec.archive_filename or "zip-upload")
        return True

    def action_sync_git(self):
        for rec in self:
            url = (rec.repo_url or "").strip().rstrip("/")
            if not url:
                raise UserError("Please provide a Git / GitHub repository URL.")
            branch = (rec.branch or "main").strip()
            if "github.com/" in url:
                clean = url[:-4] if url.endswith(".git") else url
                parts = clean.split("github.com/", 1)[1].strip("/").split("/")
                if len(parts) < 2:
                    raise UserError("Invalid GitHub repository URL. Expected https://github.com/<owner>/<repo>.")
                owner, repo_name = parts[0], parts[1]
                branches_to_try = [branch] + ([b for b in ("main", "master") if b != branch])
                last_err = None
                downloaded = None
                used_branch = branch
                for br in branches_to_try:
                    zip_url = f"https://github.com/{owner}/{repo_name}/archive/refs/heads/{br}.zip"
                    try:
                        req = urllib.request.Request(zip_url, headers={"User-Agent": "Odoo-FedEx-Repository/18.0"})
                        with urllib.request.urlopen(req, timeout=20) as resp:
                            downloaded = resp.read()
                            used_branch = br
                            break
                    except urllib.error.HTTPError as exc:
                        last_err = exc
                        continue
                    except Exception as exc:
                        raise UserError("Unable to reach GitHub: %s" % exc) from exc
                if not downloaded:
                    raise UserError("Could not fetch repository archive from GitHub (HTTP %s). Verify the repository is public and the branch name is correct." % getattr(last_err, "code", "Error"))
                if used_branch != rec.branch:
                    rec.branch = used_branch
                rec._extract_zip_bytes(downloaded, snapshot_label=f"github:{used_branch}")
                if not rec.archive_file:
                    rec.with_context(skip_extract=True).write({
                        "archive_file": base64.b64encode(downloaded),
                        "archive_filename": f"{repo_name}-{used_branch}.zip",
                    })
            else:
                git_bin = shutil.which("git")
                if not git_bin:
                    raise UserError("Git CLI is not installed on the server. Use a public GitHub URL or upload a .zip archive.")
                with tempfile.TemporaryDirectory() as tmpdir:
                    cmd = [git_bin, "clone", "--depth", "1", "--branch", branch, url, tmpdir]
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                    if proc.returncode != 0:
                        raise UserError("Git clone failed: %s" % (proc.stderr or proc.stdout).strip())
                    zip_buf = io.BytesIO()
                    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
                        for root, dirs, files in os.walk(tmpdir):
                            dirs[:] = [d for d in dirs if d.lower() not in IGNORED_PARTS]
                            for fname in files:
                                full = os.path.join(root, fname)
                                rel = os.path.relpath(full, tmpdir).replace("\\", "/")
                                zf.write(full, rel)
                    rec._extract_zip_bytes(zip_buf.getvalue(), snapshot_label=f"git:{branch}")
        return True

    def action_download_zip(self):
        self.ensure_one()
        return {"type": "ir.actions.act_url", "url": f"/fedex_repository/code/download/{self.id}", "target": "self"}

    def get_explorer_payload(self):
        self.ensure_one()
        files = [
            {
                "id": f.id,
                "path": f.path,
                "folder_path": f.folder_path or "",
                "filename": f.filename,
                "extension": f.extension or "",
                "is_text": f.is_text,
                "size_bytes": f.size_bytes,
                "line_count": f.line_count,
            }
            for f in self.file_ids.sorted(key=lambda r: (r.folder_path or "", r.filename.lower()))
        ]
        return {
            "repo": {
                "id": self.id,
                "name": self.name,
                "branch": self.branch,
                "source_type": self.source_type,
                "repo_url": self.repo_url or "",
                "file_count": self.file_count,
                "total_size_kb": self.total_size_kb,
                "commit_sha": self.commit_sha or "",
                "last_synced": fields.Datetime.to_string(self.last_synced) if self.last_synced else "",
            },
            "files": files,
        }

    def get_file_preview(self, file_id):
        self.ensure_one()
        file_rec = self.env["fedex.code.file"].browse(file_id).exists()
        if not file_rec or file_rec.repo_id != self:
            raise UserError("File not found in this repository.")
        ext = (file_rec.extension or "").lower()
        base = {
            "id": file_rec.id,
            "path": file_rec.path,
            "filename": file_rec.filename,
            "extension": ext,
            "size_bytes": file_rec.size_bytes,
            "line_count": file_rec.line_count,
            "download_url": f"/fedex_repository/code/file/{file_rec.id}",
        }
        if ext == "ipynb" and file_rec.text_content:
            try:
                nb = json.loads(file_rec.text_content)
                cells = []
                for idx, cell in enumerate(nb.get("cells", [])):
                    src = cell.get("source", "")
                    if isinstance(src, list):
                        src = "".join(src)
                    outputs = []
                    for out in cell.get("outputs", []):
                        otype = out.get("output_type")
                        if otype == "stream":
                            txt = out.get("text", "")
                            outputs.append({"type": "text", "value": "".join(txt) if isinstance(txt, list) else str(txt)})
                        elif otype in ("execute_result", "display_data"):
                            data = out.get("data", {})
                            if "image/png" in data:
                                img = data["image/png"]
                                if isinstance(img, list):
                                    img = "".join(img)
                                outputs.append({"type": "image", "value": f"data:image/png;base64,{img.strip()}"})
                            elif "text/plain" in data:
                                txt = data["text/plain"]
                                outputs.append({"type": "text", "value": "".join(txt) if isinstance(txt, list) else str(txt)})
                        elif otype == "error":
                            outputs.append({"type": "error", "value": f"{out.get('ename', 'Error')}: {out.get('evalue', '')}"})
                    cells.append({
                        "index": idx,
                        "cell_type": cell.get("cell_type", "code"),
                        "execution_count": cell.get("execution_count"),
                        "source": src,
                        "outputs": outputs,
                    })
                return {**base, "kind": "ipynb", "cells": cells}
            except (ValueError, TypeError):
                pass
        if ext in ("md", "markdown") and file_rec.is_text:
            return {**base, "kind": "markdown", "content": file_rec.text_content or ""}
        if ext in ("png", "jpg", "jpeg", "gif", "webp", "svg") and file_rec.binary_content:
            mime = "image/svg+xml" if ext == "svg" else f"image/{'jpeg' if ext == 'jpg' else ext}"
            b64 = file_rec.binary_content.decode("ascii") if isinstance(file_rec.binary_content, bytes) else file_rec.binary_content
            return {**base, "kind": "image", "data_url": f"data:{mime};base64,{b64}"}
        if file_rec.is_text:
            return {**base, "kind": "code", "content": file_rec.text_content or ""}
        return {**base, "kind": "binary"}


class FedexCodeFile(models.Model):
    _name = "fedex.code.file"
    _description = "Code Repository File"
    _order = "folder_path, filename"

    repo_id = fields.Many2one("fedex.code.repo", required=True, ondelete="cascade", index=True)
    project_id = fields.Many2one(related="repo_id.project_id", store=True, index=True)
    path = fields.Char(required=True, index=True)
    folder_path = fields.Char(index=True)
    filename = fields.Char(required=True)
    extension = fields.Char(index=True)
    is_text = fields.Boolean(default=True)
    text_content = fields.Text()
    binary_content = fields.Binary(attachment=True)
    size_bytes = fields.Integer()
    line_count = fields.Integer()
