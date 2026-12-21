# Copyright 2014-2021 Barroux Abbey (www.barroux.org)
# Copyright 2014-2021 Akretion France (www.akretion.com)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from collections import defaultdict
from datetime import timedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import format_date


class MassRequestType(models.Model):
    _name = "mass.request.type"
    _description = "Types of Mass Requests"
    _order = "name"

    name = fields.Char(string="Mass Request Type", required=True)
    code = fields.Char(string="Mass Request Code", size=5)
    quantity = fields.Integer()
    uninterrupted = fields.Boolean()
    # True for Novena and Gregorian series ; False for others


class ReligiousCommunity(models.Model):
    _name = "religious.community"
    _description = "Religious Community"

    name = fields.Char(string="Community Code", size=12, required=True)
    long_name = fields.Char(string="Community Name")
    active = fields.Boolean(default=True)


class MassRequest(models.Model):
    _name = "mass.request"
    _inherit = "analytic.mixin"
    _description = "Mass Request"
    _order = "id desc"
    _check_company_auto = True

    partner_id = fields.Many2one(
        "res.partner", string="Donor", required=True, ondelete="restrict", index=True
    )
    celebrant_id = fields.Many2one(
        "res.partner",
        domain=[("celebrant", "=", "internal")],
        ondelete="restrict",
        index=True,
        help="If the donor want the mass to be celebrated by a particular "
        "celebrant, select it here. Otherwise, leave empty.",
    )
    donation_date = fields.Date(required=True)
    request_date = fields.Date(
        string="Celebration Requested Date",
        help="If the donor want the mass to be celebrated at a particular "
        "date, select it here. Otherwise, leave empty.",
    )
    request_date_end = fields.Date(
        compute="_compute_request_date_end",
        store=True,
        string="Celebration Requested End Date",
    )
    product_id = fields.Many2one(
        "product.product",
        string="Mass Product",
        check_company=True,
        domain="[('company_id', 'in', (False, company_id)), "
        "('type', '=', 'service'), ('donation_type', '=', 'mass')]",
        required=True,
        readonly=True,
        ondelete="restrict",
    )
    type_id = fields.Many2one(
        related="product_id.mass_request_type_id",
        store=True,
        string="Mass Request Type",
    )
    uninterrupted = fields.Boolean(related="type_id.uninterrupted")
    offering = fields.Monetary(
        compute="_compute_offering",
        store=True,
        precompute=True,
        currency_field="company_currency_id",
        readonly=False,
        help="The total offering amount in company currency.",
    )
    unit_offering = fields.Monetary(
        compute="_compute_unit_offering",
        store=True,
        precompute=True,
        string="Offering per Mass",
        currency_field="company_currency_id",
        help="This field is the offering amount per mass in company currency.",
    )
    stock_account_id = fields.Many2one(
        "account.account",
        check_company=True,
        required=True,
        domain="[('company_ids', 'parent_of', company_id), ('deprecated', '=', False)]",
        default=lambda self: self.env.company.mass_stock_account_id,
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        ondelete="restrict",
        default=lambda self: self.env.company,
    )
    company_currency_id = fields.Many2one(
        related="company_id.currency_id", string="Company Currency", store=True
    )
    quantity = fields.Integer(default=1)
    # quantity = quantity in the donation line
    mass_quantity = fields.Integer(
        compute="_compute_unit_offering",
        string="Total Mass Quantity",
        store=True,
        precompute=True,
    )
    intention = fields.Char()
    line_ids = fields.One2many("mass.line", "request_id", string="Mass Lines")
    state = fields.Selection(
        [
            ("waiting", "Waiting"),
            ("started", "Started"),
            ("transfered", "Transfered"),
            ("done", "Done"),
        ],
        compute="_compute_state_mass_remaining_quantity",
        store=True,
    )
    mass_remaining_quantity = fields.Integer(
        compute="_compute_state_mass_remaining_quantity",
        store=True,
    )
    remaining_offering = fields.Monetary(
        compute="_compute_state_mass_remaining_quantity",
        store=True,
        currency_field="company_currency_id",
    )
    donation_line_id = fields.Many2one(
        "donation.line",
        string="Related Donation Line",
        readonly=True,
        check_company=True,
    )
    donation_id = fields.Many2one(
        related="donation_line_id.donation_id", string="Related Donation", store=True
    )
    transfer_id = fields.Many2one(
        "mass.request.transfer",
        string="Transfer Operation",
        copy=False,
        check_company=True,
    )

    @api.depends(
        "product_id",
        "quantity",
        "line_ids",
        "offering",
        "transfer_id",
        # Adding transfer_id.number in @api.depends to workaround the following bug:
        # if you delete a mass.request.transfer,
        # _compute_state_mass_remaining_quantity()
        # is not triggered ; with 'transfer_id.number' it is triggered
        "transfer_id.number",
    )
    def _compute_state_mass_remaining_quantity(self):
        for req in self:
            total_qty = req.product_id.mass_request_type_id.quantity * req.quantity
            remaining_qty = total_qty
            remaining_offering = req.offering
            if total_qty:
                unit_offering = req.offering / total_qty
            else:
                unit_offering = 0
            if req.line_ids:
                remaining_qty -= len(req.line_ids)
                remaining_offering = req.company_id.currency_id.round(
                    remaining_qty * unit_offering
                )
            if remaining_qty < 0:
                remaining_qty = 0
                remaining_offering = 0
            state = "waiting"
            if req.transfer_id:
                state = "transfered"
                remaining_qty = 0
                remaining_offering = 0
            elif total_qty:
                if remaining_qty == 0:
                    state = "done"
                elif remaining_qty < total_qty and req.uninterrupted:
                    state = "started"
            req.state = state
            req.mass_remaining_quantity = remaining_qty
            req.remaining_offering = remaining_offering

    @api.depends("request_date", "type_id")
    def _compute_request_date_end(self):
        for req in self:
            date_end = False
            if req.request_date and req.type_id:
                if req.type_id.quantity == 1 and req.type_id.uninterrupted:  # serie
                    # We don't do "days -1" because the calendar view shows
                    # the end date as 00:00
                    date_end = req.request_date + timedelta(req.quantity)
                else:
                    date_end = req.request_date + timedelta(req.type_id.quantity)
            req.request_date_end = date_end

    @api.depends("quantity", "product_id", "company_id")
    def _compute_offering(self):
        for req in self:
            offering = 0.0
            if req.product_id and req.company_id:
                offering = req.company_id.currency_id.round(
                    req.quantity * req.product_id.list_price
                )
            req.offering = offering

    @api.depends("product_id", "quantity", "offering")
    def _compute_unit_offering(self):
        for req in self:
            mass_quantity = 0
            unit_offering = 0.0
            if req.product_id:
                mass_quantity = (
                    req.product_id.mass_request_type_id.quantity * req.quantity
                )
            if mass_quantity:
                unit_offering = req.offering / mass_quantity
            req.unit_offering = unit_offering
            req.mass_quantity = mass_quantity

    @api.depends("product_id")
    def _compute_analytic_distribution(self):
        for req in self:
            product = req.product_id
            if product:
                account = product.with_company(
                    req.company_id.id
                )._get_product_accounts()["income"]
                distribution = self.env[
                    "account.analytic.distribution.model"
                ]._get_distribution(
                    {
                        "product_id": product.id,
                        "product_categ_id": product.categ_id.id,
                        "account_prefix": account and account.code or False,
                        "company_id": req.company_id.id,
                    }
                )
                req.analytic_distribution = distribution or req.analytic_distribution

    @api.depends("partner_id", "quantity", "type_id")
    def _compute_display_name(self):
        for request in self:
            partner_name = request.partner_id.display_name
            qty = request.quantity
            type_code = request.type_id.code
            request.display_name = f"[{qty}x{type_code}] {partner_name}"

    def unlink(self):
        for request in self:
            if request.state != "waiting":
                raise UserError(
                    self.env._(
                        "Cannot delete mass request '%s' because "
                        "it is not in Waiting state.",
                        request.display_name,
                    )
                )
        return super().unlink()

    def create_transfer_button(self):
        for req in self:
            if req.state != "waiting":
                raise UserError(
                    self.env._(
                        "Mass request '%s' cannot be transfered because it is not "
                        "in waiting state.",
                        req.display_name,
                    )
                )
        transfer = self.env["mass.request.transfer"].create(
            {"mass_request_ids": [Command.set(self.ids)]}
        )
        action = self.env["ir.actions.actions"]._for_xml_id(
            "donation_mass.mass_request_transfer_action"
        )
        action.update(
            {
                "views": False,
                "res_id": transfer.id,
                "view_mode": "form,list,pivot,graph",
            }
        )
        return action


class MassLine(models.Model):
    _name = "mass.line"
    _description = "Mass Lines"
    _order = "date desc, id desc"

    request_id = fields.Many2one(
        "mass.request",
        string="Mass Request",
        ondelete="cascade",
        index=True,
    )
    date = fields.Date(string="Celebration Date", required=True)
    partner_id = fields.Many2one(
        "res.partner", related="request_id.partner_id", string="Donor", store=True
    )
    intention = fields.Char(related="request_id.intention", string="Intention")
    company_id = fields.Many2one(
        "res.company", related="request_id.company_id", store=True
    )
    company_currency_id = fields.Many2one(
        "res.currency",
        related="request_id.company_id.currency_id",
        string="Company Currency",
        store=True,
    )
    request_date = fields.Date(
        related="request_id.request_date", store=True, string="Mass Request Date"
    )
    product_id = fields.Many2one(related="request_id.product_id", store=True)
    type_id = fields.Many2one(
        related="request_id.product_id.mass_request_type_id", store=True
    )
    unit_offering = fields.Monetary(
        string="Offering",
        currency_field="company_currency_id",
    )
    celebrant_id = fields.Many2one(
        "res.partner",
        required=True,
        index=True,
        domain=[("celebrant", "=", "internal")],
        ondelete="restrict",
    )
    conventual_id = fields.Many2one(
        "religious.community",
        string="Conventual",
        ondelete="restrict",
        index=True,
    )
    move_id = fields.Many2one("account.move", string="Journal Entry", readonly=True)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("done", "Done"),
        ],
        default="draft",
        readonly=True,
    )

    def unlink(self):
        # Get the last journal date
        mass_line = self.search([], limit=1, order="date desc")
        if mass_line:  # we should always have 1, unless if self is empty
            last_date = mass_line.date
            for mass in self:
                if mass.state == "done":
                    raise UserError(
                        self.env._(
                            "Cannot delete mass line dated %(date)s for %(partner)s "
                            "because it is in 'Done' state.",
                            date=format_date(self.env, mass.date),
                            partner=mass.partner_id.display_name,
                        )
                    )
                if mass.type_id.uninterrupted and mass.date < last_date:
                    raise UserError(
                        self.env._(
                            "Cannot delete mass dated %(date)s for %(partner)s "
                            "because it is a %(mass_type_name)s which is an "
                            "uninterrupted mass.",
                            date=format_date(self.env, mass.date),
                            partner=mass.partner_id.display_name,
                            mass_type_name=mass.type_id.display_name,
                        )
                    )
        return super().unlink()


class MassRequestTransfer(models.Model):
    _name = "mass.request.transfer"
    _description = "Transfered Mass Requests"
    _rec_name = "number"
    _check_company_auto = True
    _order = "id desc"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    number = fields.Char(
        string="Transfer Number",
        default=lambda self: self.env._("New"),
        readonly=True,
        copy=False,
    )
    celebrant_id = fields.Many2one(
        "res.partner",
        # required=False because when we create a transfer from mass.request list view
        # celebrant_id is not set
        required=False,
        index=True,
        domain=[("celebrant", "=", "external")],
        ondelete="restrict",
        tracking=True,
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        ondelete="restrict",
        default=lambda self: self.env.company,
        tracking=True,
    )
    company_currency_id = fields.Many2one(
        "res.currency",
        related="company_id.currency_id",
        string="Company Currency",
        store=True,
    )
    transfer_date = fields.Date(
        required=True,
        default=fields.Date.context_today,
        tracking=True,
    )
    mass_request_ids = fields.One2many(
        "mass.request",
        "transfer_id",
        string="Mass Requests",
    )
    move_id = fields.Many2one(
        "account.move", string="Journal Entry", readonly=True, check_company=True
    )
    amount_total = fields.Monetary(
        compute="_compute_transfer_totals",
        currency_field="company_currency_id",
        store=True,
        tracking=True,
    )
    mass_total = fields.Integer(
        compute="_compute_transfer_totals",
        string="Total Mass Quantity",
        store=True,
        tracking=True,
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("done", "Done"),
        ],
        readonly=True,
        default="draft",
        tracking=True,
    )

    @api.depends(
        "mass_request_ids",
        "mass_request_ids.mass_quantity",
        "mass_request_ids.offering",
    )
    def _compute_transfer_totals(self):
        rg_res = self.env["mass.request"]._read_group(
            [("transfer_id", "in", self.ids)],
            groupby=["transfer_id"],
            aggregates=["mass_quantity:sum", "offering:sum"],
        )
        mapped_data = {
            trf.id: {
                "mass_quantity": mass_qty_total,
                "offering": offering_total,
            }
            for (trf, mass_qty_total, offering_total) in rg_res
        }
        for trf in self:
            trf.amount_total = mapped_data.get(trf.id, {"offering": 0}).get("offering")
            trf.mass_total = mapped_data.get(trf.id, {"mass_quantity": 0}).get(
                "mass_quantity"
            )

    @api.depends("number", "celebrant_id", "state")
    def _compute_display_name(self):
        for trf in self:
            name = trf.number
            if trf.celebrant_id:
                name = " ".join([name, trf.celebrant_id.display_name])
            if trf.state == "draft":
                draft_label = self.env._("Draft")
                name = f"{name} ({draft_label})"
            trf.display_name = name

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "company_id" in vals:
                self = self.with_company(vals["company_id"])
            if vals.get("number", self.env._("New")) == self.env._("New"):
                vals["number"] = self.env["ir.sequence"].next_by_code(
                    "mass.request.transfer", vals.get("transfer_date")
                ) or self.env._("New")
        return super().create(vals_list)

    @api.model
    def _prepare_mass_transfer_move(self):
        movelines = []
        stock_aml = defaultdict(float)  # key = account_id, value = amount
        for request in self.mass_request_ids:
            stock_account_id = request.stock_account_id.id or False
            if not stock_account_id:
                raise UserError(
                    self.env._(
                        "Missing stock account on mass request %s.",
                        request.display_name,
                    )
                )
            if stock_account_id:
                stock_aml[stock_account_id] += request.offering

        partner_id = self.celebrant_id.id
        for stock_account_id, stock_amount in stock_aml.items():
            movelines.append(
                Command.create(
                    {
                        "credit": 0,
                        "debit": stock_amount,
                        "account_id": stock_account_id,
                        "partner_id": partner_id,
                    }
                )
            )

        # counter-part
        movelines.append(
            Command.create(
                {
                    "debit": 0,
                    "credit": self.amount_total,
                    "account_id": self.celebrant_id.property_account_payable_id.id,
                    "partner_id": partner_id,
                    "display_type": "payment_term",
                },
            )
        )

        vals = {
            "journal_id": self.company_id.mass_validation_journal_id.id,
            # Same journal as validation journal ?
            "date": self.transfer_date,
            "ref": self.number,
            "line_ids": movelines,
            "company_id": self.company_id.id,
        }
        return vals

    def validate(self):
        self.ensure_one()
        if not self.celebrant_id:
            raise UserError(
                self.env._(
                    "Celebrant is not set on mass request transfer '%s'.",
                    self.display_name,
                )
            )
        if not self.mass_request_ids:
            raise UserError(
                self.env._(
                    "Cannot validate mass request transfer %s because it has no "
                    "mass requests."
                )
            )
        if not self.company_id.mass_validation_journal_id:
            raise UserError(
                self.env._(
                    "The 'Mass Validation Journal' is not set on company '%s'.",
                    self.company_id.display_name,
                )
            )

        # Create account move
        move_vals = self._prepare_mass_transfer_move()
        from pprint import pprint

        pprint(move_vals)
        move = self.env["account.move"].create(move_vals)
        if self.company_id.mass_post_move:
            move._post(soft=False)

        transfer_vals = {
            "state": "done",
            "move_id": move.id,
        }
        self.write(transfer_vals)
        stock_account = self.company_id.mass_stock_account_id
        if move.state == "posted" and stock_account.reconcile:
            total = 0.0
            to_rec = self.env["account.move.line"]
            for line in move.line_ids:
                if line.account_id == stock_account:
                    total += line.balance
                    to_rec |= line
            for mass_req in self.mass_request_ids:
                if (
                    mass_req.donation_id.move_id
                    and mass_req.donation_id.move_id.state == "posted"
                ):
                    for line in mass_req.donation_id.move_id.line_ids:
                        # I add "line not in to_rec" because several mass requests can
                        # be in the same donation and therefore have the
                        # same account.move
                        if line.account_id == stock_account and line not in to_rec:
                            total += line.balance
                            to_rec |= line
            if self.company_id.currency_id.is_zero(total):
                to_rec.reconcile()

    def back_to_draft(self):
        self.ensure_one()
        if self.move_id:
            move = self.move_id
            if move.state == "posted":
                move.button_cancel()
            move.with_context(force_delete=True).unlink()
        self.write({"state": "draft"})

    def unlink(self):
        for trf in self:
            if trf.state == "done":
                raise UserError(
                    self.env._(
                        "Cannot delete mass request transfer dated %(date)s for "
                        "%(celebrant)s because it is in 'Done' state.",
                        date=format_date(self.env, trf.transfer_date),
                        celebrant=trf.celebrant_id.display_name,
                    )
                )
        return super().unlink()
