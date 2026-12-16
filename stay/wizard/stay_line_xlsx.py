# Copyright 2026 Akretion France (https://www.akretion.com)
# @author: Alexis de Lattre <alexis.delattre@akretion.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

import base64
import logging
from collections import defaultdict
from datetime import timedelta
from io import BytesIO

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import format_datetime

_logger = logging.getLogger(__name__)

try:
    import xlsxwriter
except (OSError, ImportError) as err:
    _logger.debug("Cannot import xlsxwriter. Error details below.")
    _logger.debug(err)


class StayLineXlsx(models.TransientModel):
    _name = "stay.line.xlsx"
    _description = "Excel Stay Line Export"

    company_id = fields.Many2one("res.company", required=True)
    start_date = fields.Date(required=True)
    end_date = fields.Date(required=True)
    show_rooms = fields.Boolean()
    show_picnic = fields.Boolean()
    show_breakfast = fields.Boolean()
    group_ids = fields.Many2many(
        "stay.group", string="Groups", domain="[('company_id', '=', company_id)]"
    )
    file_xlsx = fields.Binary(readonly=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        company_id = self.env.company.id
        today_dt = fields.Date.context_today(self)
        end_date_dt = today_dt + timedelta(9)
        if self.env.user.context_stay_group_id:
            groups = self.env.user.context_stay_group_id
        else:
            groups = self.env["stay.group"].search([("company_id", "=", company_id)])
        res.update(
            {
                "start_date": today_dt,
                "end_date": end_date_dt,
                "group_ids": [Command.set(groups.ids)],
                "company_id": company_id,
            }
        )
        return res

    def _prepare_styles(self, workbook):
        font_size = 10
        header_font_size = 12
        total_bg_color = "#e6e6e6"
        sprops = {
            "title": {
                "bold": True,
                "font_size": 20,
                "align": "left",
                "valign": "vcenter",
            },
            "small": {
                "font_size": 7,
            },
            "header": {
                "bold": True,
                "font_size": header_font_size,
                "align": "left",
                "valign": "vcenter",
            },
            "header_date": {
                "bold": True,
                "num_format": "dd/mm/yy",
                "align": "center",
                "font_size": font_size,
            },
            "header_dayofweek": {
                "bold": True,
                "num_format": "dddd",
                "align": "center",
                "font_size": font_size,
            },
            "header_mtype": {
                "bold": True,
                "align": "center",
                "font_size": font_size - 1,
            },
            "cell": {
                "font_size": font_size,
                "align": "left",
                "text_wrap": True,
                "valign": "top",
            },
            "cell_int": {"font_size": font_size, "align": "center"},
            "total": {
                "font_size": header_font_size,
                "bold": True,
                "align": "right",
                "bg_color": total_bg_color,
            },
            "total_int": {
                "font_size": font_size,
                "align": "center",
                "bold": True,
                "bg_color": total_bg_color,
            },
        }
        return {key: workbook.add_format(props) for key, props in sprops.items()}

    def _prepare_tab(self):
        res = {}
        base_domain = [
            ("date", ">=", self.start_date),
            ("date", "<=", self.end_date),
            ("company_id", "=", self.company_id.id),
        ]
        if not self.group_ids:
            # take everything
            res[self.env._("All")] = base_domain
        else:
            for group in self.group_ids:
                res[group.name] = [("group_id", "=", group.id)] + base_domain
        return res

    def _write_line_with_stay(
        self, line, field, sheet, date_mtype2col, stay2i, col2total, styles
    ):
        qty = line[f"{field}_qty"]
        if qty:
            col = date_mtype2col[line.date][field]
            sheet.write(
                stay2i[line.stay_id],
                col,
                qty,
                styles["cell_int"],
            )
            col2total[col] += qty

    def _write_line_without_stay(
        self, line, field, sheet, i, date_mtype2col, col2total, styles
    ):
        qty = line[f"{field}_qty"]
        if qty:
            col = date_mtype2col[line.date][field]
            sheet.write(i, col, qty, styles["cell_int"])
            col2total[col] += qty

    def run(self):  # noqa: C901
        self.ensure_one()
        start_date = self.start_date
        end_date = self.end_date
        if end_date < start_date:
            raise UserError(self.env._("End date must be after start date."))
        has_breakfast = self.env.user.has_group("stay.group_stay_breakfast")
        has_picnic = self.env.user.has_group("stay.group_stay_picnic")
        mtype2label = {  # we use abbrev here
            "breakfast": self.env._("Bfast"),
            "lunch": self.env._("Lun."),
            "picnic_lunch": self.env._("PN"),
            "dinner": self.env._("Dinner"),
        }
        fields_list = []
        if has_breakfast and self.show_breakfast:
            fields_list.append("breakfast")
        fields_list.append("lunch")
        if has_picnic and self.show_picnic:
            fields_list.append("picnic_lunch")
        fields_list.append("dinner")
        date_mtype2col = {}  # key = date / value = {meal_type: col}
        date = start_date
        start_col = self.show_rooms and 2 or 1
        col_num = start_col
        while date <= end_date:
            date_mtype2col[date] = {}
            for field in fields_list:
                date_mtype2col[date][field] = col_num
                col_num += 1
            date += timedelta(1)
        file_data = BytesIO()
        workbook = xlsxwriter.Workbook(file_data)
        # STYLES
        styles = self._prepare_styles(workbook)
        meals_str = self.env._("Meals")
        margin = 0.7 / 2.54
        for group_name, base_domain in self._prepare_tab().items():
            sheet = workbook.add_worksheet(group_name)
            sheet.set_landscape()
            sheet.set_margins(margin, margin, margin, margin)
            sheet.set_column(0, 0, 22)
            sheet.set_column(1, 1, 10)
            sheet.set_row(0, 35)
            i = 0
            # title
            sheet.write(i, 0, f"{meals_str} - {self.company_id.name}", styles["title"])
            i += 1
            sheet.set_row(1, 12)
            edit_time = self.env._(
                "Edited on %s", format_datetime(self.env, fields.Datetime.now())
            )
            sheet.write(i, 0, edit_time, styles["small"])
            i += 1
            # header
            header_dayofweek_i = i
            header_date_i = i + 1
            header_bottom_i = i + 2
            for date, meal_type2col in date_mtype2col.items():
                col = meal_type2col[fields_list[0]]
                sheet.merge_range(
                    header_dayofweek_i,
                    col,
                    header_dayofweek_i,
                    col + len(fields_list) - 1,
                    date,
                    styles["header_dayofweek"],
                )
                sheet.merge_range(
                    header_date_i,
                    col,
                    header_date_i,
                    col + len(fields_list) - 1,
                    date,
                    styles["header_date"],
                )
                for mtype, col in meal_type2col.items():
                    sheet.write(
                        header_bottom_i, col, mtype2label[mtype], styles["header_mtype"]
                    )
                    sheet.set_column(col, col, 4)

            sheet.write(header_bottom_i, 0, self.env._("Guests"), styles["header"])
            if self.show_rooms:
                sheet.write(header_bottom_i, 1, self.env._("Rooms"), styles["header"])
            i += 2
            # content
            # linked to a stay
            col2total = defaultdict(int)
            first_line = i + 2
            lines = self.env["stay.line"].search(
                base_domain + [("stay_id", "!=", False)]
            )
            stay2i = {}
            for line in lines:
                stay = line.stay_id
                if stay not in stay2i:
                    i += 1
                    stay2i[stay] = i
                    sheet.write(i, 0, stay.partner_name, styles["cell"])
                    if self.show_rooms:
                        sheet.write(i, 1, stay.rooms_display_name, styles["cell"])
                for field in fields_list:
                    self._write_line_with_stay(
                        line, field, sheet, date_mtype2col, stay2i, col2total, styles
                    )
            # not linked to a stay
            lines = self.env["stay.line"].search(
                base_domain + [("stay_id", "=", False)]
            )
            for line in lines:
                i += 1
                sheet.write(i, 0, line.partner_name, styles["cell"])  # adapt to size
                for field in fields_list:
                    self._write_line_without_stay(
                        line, field, sheet, i, date_mtype2col, col2total, styles
                    )
            i += 1
            # total line
            sheet.write(i, 0, self.env._("Totals:"), styles["total"])
            sheet.write(i, 1, "", styles["total"])
            col = start_col
            while col <= date_mtype2col[end_date]["dinner"]:
                letter = xlsxwriter.utility.xl_col_to_name(col)
                formula = f"=SUM({letter}{first_line}:{letter}{i})"
                sheet.write_formula(
                    i, col, formula, styles["total_int"], col2total.get(col)
                )
                col += 1

        workbook.close()
        file_data.seek(0)
        export_file_b64 = base64.encodebytes(file_data.read())
        file_data.close()
        filename = (
            f"{meals_str}_{start_date.strftime('%Y%m%d')}_"
            f"{end_date.strftime('%Y%m%d')}.xlsx"
        )
        self.write({"file_xlsx": export_file_b64})
        action = {
            "name": self.env._("Meals"),
            "type": "ir.actions.act_url",
            "url": f"web/content/{self._name}/{self.id}/file_xlsx/{filename}",
            "target": "self",
        }
        return action
