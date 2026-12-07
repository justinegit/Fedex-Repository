from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class FedexAddMemberWizard(models.TransientModel):
    _name = "fedex.add.member.wizard"
    _description = "Add Project Members"

    project_id = fields.Many2one("fedex.project", required=True, readonly=True)
    association_type = fields.Selection([
        ("lead_professor", "Lead Professor"),
        ("co_pi", "Co-Principal Investigator"),
        ("researcher", "Researcher"),
        ("phd_student", "PhD Student"),
        ("mtech_student", "MTech Student"),
        ("btech_student", "BTech Student"),
        ("postdoc_researcher", "Post Doctoral Researcher"),
    ], string="Association Type")
    role_id = fields.Many2one("fedex.project.role", string="Role (Auto)")
    role_group = fields.Selection(related="role_id.role_group")
    available_partner_ids = fields.Many2many("res.partner", compute="_compute_available_partner_ids")
    partner_ids = fields.Many2many("res.partner", string="People", required=True)
    start_date = fields.Date(required=True, default=fields.Date.context_today)
    expected_end_date = fields.Date()

    @api.depends("role_id", "role_id.role_group", "association_type")
    def _compute_available_partner_ids(self):
        Partner = self.env["res.partner"]
        for rec in self:
            if rec.role_id:
                rec.available_partner_ids = Partner.search([(f"is_{rec.role_id.role_group}", "=", True)])
            elif rec.association_type in ("lead_professor", "co_pi"):
                rec.available_partner_ids = Partner.search([("is_faculty", "=", True)])
            elif rec.association_type in ("phd_student", "mtech_student", "btech_student", "researcher", "postdoc_researcher"):
                rec.available_partner_ids = Partner.search(["|", ("is_student", "=", True), ("is_faculty", "=", True)])
            else:
                rec.available_partner_ids = Partner.search(
                    ["|", "|", ("is_student", "=", True), ("is_faculty", "=", True), ("is_staff", "=", True)]
                )

    @api.onchange("role_id")
    def _onchange_role_id(self):
        if self.role_id and self.partner_ids:
            flag = f"is_{self.role_id.role_group}"
            self.partner_ids = self.partner_ids.filtered(lambda p: getattr(p, flag, False))

    @api.constrains("expected_end_date", "start_date")
    def _check_dates(self):
        for rec in self:
            if rec.expected_end_date and rec.expected_end_date < rec.start_date:
                raise ValidationError("Expected end date cannot be before start date.")

    def action_add(self):
        self.ensure_one()
        if not self.partner_ids:
            raise UserError("Please select at least one person to add.")
        Member = self.env["fedex.project.member"]
        for partner in self.partner_ids:
            role = self.role_id or Member._default_role_for_member(partner, self.association_type)
            if not role:
                raise ValidationError("Could not determine a project role for %s." % partner.name)
            existing = Member.search([
                ("project_id", "=", self.project_id.id),
                ("partner_id", "=", partner.id),
                ("role_id", "=", role.id),
                ("start_date", "=", self.start_date),
            ], limit=1)
            if existing:
                raise ValidationError("%s already holds the %s role on this project from %s." % (partner.name, role.name, self.start_date))
            Member.create({
                "project_id": self.project_id.id,
                "partner_id": partner.id,
                "role_id": role.id,
                "association_type": self.association_type,
                "start_date": self.start_date,
                "expected_end_date": self.expected_end_date,
            })
        return {"type": "ir.actions.act_window_close"}
