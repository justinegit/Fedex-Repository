import base64
import io
import json
import zipfile
from datetime import date
from odoo.tests.common import TransactionCase


class TestFedexCodeAndCredentials(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.institution = cls.env["fedex.institution"].search([], limit=1)
        cls.degree = cls.env["fedex.degree"].search([], limit=1)
        cls.department = cls.env["fedex.department"].search([("institution_id", "=", cls.institution.id)], limit=1)
        cls.centre = cls.env["fedex.centre"].search([], limit=1)
        cls.proj_type = cls.env["fedex.project.type"].search([], limit=1)

    def _make_student(self, suffix="code"):
        return self.env["fedex.student"].create({
            "name": f"Code Student {suffix}",
            "email": f"codestudent.{suffix}@example.com",
            "degree_id": self.degree.id,
            "institution_id": self.institution.id,
            "department_id": self.department.id,
            "grading_scale": "cgpa10",
            "cgpa": 9.0,
            "status": "completed",
            "certificate_issued": True,
            "certificate_issue_date": date.today(),
        })

    def test_member_role_auto_derived_from_profile_and_association(self):
        student = self._make_student("autorole")
        project = self.env["fedex.project"].create({
            "name": "Auto Role Project",
            "centre_id": self.centre.id,
            "type_id": self.proj_type.id,
        })
        member = self.env["fedex.project.member"].create({
            "project_id": project.id,
            "partner_id": student.partner_id.id,
            "association_type": "btech_student",
            "start_date": date.today(),
        })
        self.assertEqual(member.role_id.role_group, "student")
        self.assertTrue(student.certificate_issued)

    def test_code_repo_zip_extraction_and_ipynb_preview(self):
        project = self.env["fedex.project"].create({
            "name": "Code Repo Project",
            "centre_id": self.centre.id,
            "type_id": self.proj_type.id,
        })
        nb = {
            "cells": [
                {"cell_type": "markdown", "source": ["# Route Analysis\n", "Summary"]},
                {"cell_type": "code", "execution_count": 1, "source": ["print('hello fedex')"], "outputs": [{"output_type": "stream", "text": ["hello fedex\n"]}]},
            ]
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("my_repo/README.md", "# Demo Repo\nFedEx research code.")
            zf.writestr("my_repo/src/model.py", "def run():\n    return 42\n")
            zf.writestr("my_repo/notebooks/Exercises_1.ipynb", json.dumps(nb))
        repo = self.env["fedex.code.repo"].create({
            "name": "Optimization Repo",
            "project_id": project.id,
            "source_type": "zip",
            "archive_filename": "my_repo.zip",
            "archive_file": base64.b64encode(buf.getvalue()),
        })
        self.assertEqual(repo.file_count, 3)
        payload = repo.get_explorer_payload()
        paths = {f["path"] for f in payload["files"]}
        self.assertEqual(paths, {"README.md", "src/model.py", "notebooks/Exercises_1.ipynb"})
        nb_file = next(f for f in payload["files"] if f["filename"] == "Exercises_1.ipynb")
        preview = repo.get_file_preview(nb_file["id"])
        self.assertEqual(preview["kind"], "ipynb")
        self.assertEqual(len(preview["cells"]), 2)
        self.assertEqual(preview["cells"][1]["outputs"][0]["value"], "hello fedex\n")

    def test_create_student_user_credentials_wizard(self):
        student = self._make_student("login")
        self.assertEqual(student.login_state, "none")
        wizard = self.env["fedex.create.user.wizard"].with_context(
            default_partner_id=student.partner_id.id,
            default_name=student.name,
            default_login=student.email,
            default_role_type="student",
        ).create({
            "partner_id": student.partner_id.id,
            "name": student.name,
            "login": student.email,
            "password": "TestPassword123!",
            "role_type": "student",
        })
        wizard.action_save_user()
        student.invalidate_recordset(["user_id", "login_state"])
        self.assertTrue(student.user_id)
        self.assertEqual(student.login_state, "active")
        self.assertTrue(student.user_id.has_group("fedex_repository.group_student"))

    def test_python_act_window_actions_include_views(self):
        student = self._make_student("actions")
        project = self.env["fedex.project"].create({
            "name": "Action Views Project",
            "centre_id": self.centre.id,
            "type_id": self.proj_type.id,
        })
        actions = [
            project.action_add_members(),
            project.action_upload_document(),
            project.action_add_code_repo(),
            student.action_create_user_account(),
            student.action_upload_document(),
            student.action_open_projects(),
            student.action_open_documents(),
            student.partner_id.action_open_student_profiles(),
        ]
        for act in actions:
            self.assertEqual(act.get("type"), "ir.actions.act_window")
            self.assertIsInstance(act.get("views"), list)
            self.assertTrue(len(act["views"]) >= 1)
