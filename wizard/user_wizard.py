from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FedexCreateUserWizard(models.TransientModel):
    _name = "fedex.create.user.wizard"
    _description = "Create or Update FedEx Login Account"

    partner_id = fields.Many2one("res.partner", required=True, readonly=True)
    name = fields.Char(required=True)
    login = fields.Char(string="Login Email", required=True)
    password = fields.Char(string="Initial / New Password", help="Leave blank to keep existing password or send reset invitation.")
    role_type = fields.Selection([
        ("student", "Student"),
        ("faculty", "Faculty"),
        ("coordinator", "Staff / Coordinator"),
        ("repository_manager", "Repository Manager"),
        ("management", "Management (Read-Only)"),
    ], required=True, default="student")
    centre_ids = fields.Many2many("fedex.centre", string="Assigned Centres")
    existing_user_id = fields.Many2one("res.users", compute="_compute_existing_user", string="Existing User")
    active = fields.Boolean(default=True, string="Account Active")

    @api.depends("partner_id", "login")
    def _compute_existing_user(self):
        Users = self.env["res.users"].with_context(active_test=False)
        for rec in self:
            user = rec.partner_id.user_ids[:1]
            if not user and rec.login:
                user = Users.search([("login", "=ilike", rec.login.strip())], limit=1)
            rec.existing_user_id = user.id if user else False

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if res.get("partner_id"):
            partner = self.env["res.partner"].browse(res["partner_id"])
            user = partner.user_ids[:1]
            if user:
                res["login"] = user.login
                res["active"] = user.active
                res["centre_ids"] = [(6, 0, user.fedex_centre_ids.ids)]
        return res

    def action_save_user(self):
        self.ensure_one()
        login = (self.login or "").strip().lower()
        if not login:
            raise UserError("A login email address is required.")

        group_xmlid_map = {
            "student": "fedex_repository.group_student",
            "faculty": "fedex_repository.group_faculty",
            "coordinator": "fedex_repository.group_coordinator",
            "repository_manager": "fedex_repository.group_repository_manager",
            "management": "fedex_repository.group_management",
        }
        fedex_group = self.env.ref(group_xmlid_map[self.role_type])
        internal_group = self.env.ref("base.group_user")

        Users = self.env["res.users"].with_context(active_test=False, no_reset_password=True)
        user = self.partner_id.user_ids[:1]
        conflict = Users.search([("login", "=ilike", login), ("id", "!=", user.id if user else 0)], limit=1)
        if conflict:
            raise ValidationError("Another user already uses login '%s'." % login)

        all_fedex_groups = [
            self.env.ref(x).id
            for x in (
                "fedex_repository.group_student",
                "fedex_repository.group_faculty",
                "fedex_repository.group_coordinator",
                "fedex_repository.group_repository_manager",
                "fedex_repository.group_management",
            )
        ]

        if user:
            group_cmds = [(3, gid) for gid in all_fedex_groups if gid != fedex_group.id]
            group_cmds += [(4, internal_group.id), (4, fedex_group.id)]
            vals = {
                "login": login,
                "active": self.active,
                "groups_id": group_cmds,
                "fedex_centre_ids": [(6, 0, self.centre_ids.ids)],
            }
            if self.password:
                vals["password"] = self.password
            user.write(vals)
        else:
            vals = {
                "name": self.name,
                "login": login,
                "email": login,
                "partner_id": self.partner_id.id,
                "active": self.active,
                "groups_id": [(6, 0, [internal_group.id, fedex_group.id])],
                "fedex_centre_ids": [(6, 0, self.centre_ids.ids)],
            }
            if self.password:
                vals["password"] = self.password
            Users.create(vals)

        return {"type": "ir.actions.act_window_close"}
