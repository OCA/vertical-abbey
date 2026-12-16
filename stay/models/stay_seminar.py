# Copyright 2026 Akretion France (https://www.akretion.com/)
# @author: Alexis de Lattre <alexis.delattre@akretion.com>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.misc import format_date


class StaySeminar(models.Model):
    _name = "stay.seminar"
    _description = "Stay Seminar"
    _order = "arrival_date"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _check_company_auto = True

    name = fields.Char(string="Title", required=True, tracking=True)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        readonly=True,
        index=True,
    )
    state = fields.Selection(
        [
            ("open", "Open for Registration"),
            ("full", "Full"),
            ("current", "Current"),
            ("done", "Finished"),
            ("cancel", "Cancelled"),
        ],
        required=True,
        default="open",
        tracking=True,
    )
    arrival_date = fields.Date(tracking=True)
    departure_date = fields.Date(
        tracking=True,
        compute="_compute_departure_date",
        store=True,
        readonly=False,
        precompute=True,
    )
    arrival_time = fields.Selection(
        [
            ("morning", "Morning"),
            ("afternoon", "Afternoon"),
            ("evening", "Evening"),
        ],
        tracking=True,
    )
    departure_time = fields.Selection(
        [
            ("morning", "Morning"),
            ("afternoon", "Afternoon"),
            ("evening", "Evening"),
        ],
        tracking=True,
    )
    group_id = fields.Many2one(
        "stay.group",
        tracking=True,
        domain="[('company_id', '=', company_id)]",
        check_company=True,
        default=lambda self: self.env.user.context_stay_group_id.id or False,
        index=True,
    )
    # for filter
    my_stay_group = fields.Boolean(
        compute="_compute_my_stay_group", search="_search_my_stay_group"
    )
    refectory_id = fields.Many2one(
        "stay.refectory",
        tracking=True,
        copy=False,
        domain="[('company_id', '=', company_id)]",
        check_company=True,
    )
    max_guest_qty = fields.Integer(string="Max Number of Guests", tracking=True)
    guest_qty = fields.Integer(compute="_compute_guest_qty", store=True)
    overbooked = fields.Boolean(compute="_compute_guest_qty", store=True)
    stay_ids = fields.One2many(
        "stay.stay", "seminar_id", string="Stays", domain=[("state", "!=", "cancel")]
    )
    stay_count = fields.Integer(compute="_compute_stay_count")
    description = fields.Html()
    organizer_partner_id = fields.Many2one(
        "res.partner", string="Organizer", tracking=True
    )

    _sql_constraints = [
        (
            "name_company_uniq",
            "unique(name, company_id)",
            "A seminar with the same name already exists in this company.",
        ),
        (
            "max_guest_qty_positive",
            "CHECK(max_guest_qty >= 0)",
            "The maximum number of guests cannot be negative.",
        ),
    ]

    @api.constrains("arrival_date", "arrival_time", "departure_date", "departure_time")
    def _check_seminar(self):
        for seminar in self:
            if seminar.arrival_time and not seminar.arrival_date:
                raise ValidationError(
                    self.env._(
                        "Seminar '%(name)s' has an arrival time but no arrival date.",
                        name=seminar.name,
                    )
                )
            if seminar.departure_time and not seminar.departure_date:
                raise ValidationError(
                    self.env._(
                        "Seminar '%(name)s' has a departure time but no "
                        "departure date.",
                        name=seminar.name,
                    )
                )
            if seminar.arrival_date and seminar.departure_date:
                if seminar.departure_date < seminar.arrival_date:
                    raise ValidationError(
                        self.env._(
                            "Seminar '%(name)s' has an arrival date (%(arrival_date)s) "
                            "which is after the departure date (%(departure_date)s).",
                            name=seminar.name,
                            arrival_date=format_date(self.env, seminar.arrival_date),
                            departure_date=format_date(
                                self.env, seminar.departure_date
                            ),
                        )
                    )
                if (
                    seminar.departure_date == seminar.arrival_date
                    and seminar.arrival_time
                    and seminar.departure_time
                ):
                    if (
                        seminar.arrival_time == "afternoon"
                        and seminar.departure_time == "morning"
                    ) or (
                        seminar.arrival_time == "evening"
                        and seminar.departure_time in ("morning", "afternoon")
                    ):
                        raise ValidationError(
                            self.env._(
                                "Seminar '%(name)s' has an arrival date and departure "
                                "date on the same day (%(date)s) but the arrival time "
                                "and departure time are incompatible.",
                                name=seminar.name,
                                date=format_date(self.env, seminar.arrival_date),
                            )
                        )

    @api.depends("stay_ids.guest_qty", "stay_ids.state", "max_guest_qty")
    def _compute_guest_qty(self):
        rg_res = self.env["stay.stay"]._read_group(
            [("seminar_id", "in", self.ids), ("state", "!=", "cancel")],
            groupby=["seminar_id"],
            aggregates=["guest_qty:sum"],
        )
        mapped_data = {
            seminar.id: total_guest_qty for (seminar, total_guest_qty) in rg_res
        }
        for seminar in self:
            guest_qty = mapped_data.get(seminar.id, 0)
            overbooked = bool(
                seminar.max_guest_qty and guest_qty > seminar.max_guest_qty
            )
            seminar.guest_qty = guest_qty
            seminar.overbooked = overbooked

    @api.depends("stay_ids")
    def _compute_stay_count(self):
        rg_res = self.env["stay.stay"]._read_group(
            [("seminar_id", "in", self.ids), ("state", "!=", "cancel")],
            groupby=["seminar_id"],
            aggregates=["__count"],
        )
        mapped_data = {seminar.id: stay_count for (seminar, stay_count) in rg_res}
        for seminar in self:
            seminar.stay_count = mapped_data.get(seminar.id, 0)

    @api.depends("arrival_date")
    def _compute_departure_date(self):
        for seminar in self:
            if seminar.arrival_date and (
                not seminar.departure_date
                or seminar.departure_date < seminar.arrival_date
            ):
                seminar.departure_date = seminar.arrival_date

    def _compute_display_name(self):
        for seminar in self:
            if seminar.max_guest_qty:
                dname = f"{seminar.name} ({seminar.guest_qty}/{seminar.max_guest_qty})"
            else:
                dname = f"{seminar.name} ({seminar.guest_qty})"
            seminar.display_name = dname

    @api.depends_context("uid")
    @api.depends("group_id")
    def _compute_my_stay_group(self):
        for seminar in self:
            my_stay_group = False
            if (
                self.env.user.context_stay_group_id
                and seminar.group_id == self.env.user.context_stay_group_id
            ):
                my_stay_group = True
            seminar.my_stay_group = my_stay_group

    def _search_my_stay_group(self, operator, value):
        if self.env.user.context_stay_group_id:
            if operator == "=" and value:
                return [("group_id", "=", self.env.user.context_stay_group_id.id)]
            else:
                return [("group_id", "!=", self.env.user.context_stay_group_id.id)]
        else:
            return []

    def stay_count_button(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id("stay.stay_action")
        action["context"] = {"search_default_seminar_id": self.id}
        return action

    def cancel_button(self):
        self.ensure_one()
        self.write({"state": "cancel"})

    def full_button(self):
        self.ensure_one()
        self.write({"state": "full"})

    def open_button(self):
        self.ensure_one()
        self.write({"state": "open"})
