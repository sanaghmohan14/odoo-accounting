from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, _


PL_ACCOUNT_TYPES = (
    'income',
    'income_other',
    'expense',
    'expense_depreciation',
    'expense_direct_cost',
)


class BalanceSheetReport(models.AbstractModel):
    _name = 'om.balance.sheet.report'
    _description = 'Enterprise-style Balance Sheet Report'

    def _get_branch_company_ids(self):
        return self.env['account.move.line']._branch_ids(self.env.company.id)

    def _compute_account_debit_credit_balance(self, date_to, target_move, company_ids, date_from=False, strict_range=False):
        """Return {account_id: {'debit': float, 'credit': float, 'balance': float}}."""
        ctx = {
            'date_from': date_from,
            'date_to': date_to,
            'state': target_move,
            'strict_range': strict_range,
            'company_id': self.env.company.id,
        }
        aml = self.env['account.move.line'].with_context(**ctx)
        aml.flush_model()
        tables, where_clause, where_params = aml._query_get()
        tables = tables.replace('"', '') if tables else 'account_move_line'
        where_sql = f"WHERE {where_clause}" if where_clause.strip() else ""
        query = f"""
            SELECT account_id,
                   COALESCE(SUM(debit), 0) AS debit,
                   COALESCE(SUM(credit), 0) AS credit,
                   COALESCE(SUM(debit), 0) - COALESCE(SUM(credit), 0) AS balance
            FROM {tables}
            {where_sql}
            GROUP BY account_id
        """
        self.env.cr.execute(query, tuple(where_params))
        return {
            row['account_id']: {
                'debit': row['debit'],
                'credit': row['credit'],
                'balance': row['balance'],
            }
            for row in self.env.cr.dictfetchall()
        }

    def _compute_account_balances(self, date_to, target_move, company_ids, date_from=False, strict_range=False):
        """Return {account_id: balance} summed for the given date range and active company/branches."""
        data = self._compute_account_debit_credit_balance(
            date_to, target_move, company_ids, date_from=date_from, strict_range=strict_range,
        )
        return {acc_id: vals['balance'] for acc_id, vals in data.items()}

    def _resolve_comparison_date(self, date_to_str, comparison, comparison_date_to=None):
        if comparison == 'none':
            return None
        base_date = fields.Date.from_string(date_to_str)
        if comparison == 'previous_period':
            # End of previous month relative to date_to
            prev_month_end = base_date.replace(day=1) - relativedelta(days=1)
            return fields.Date.to_string(prev_month_end)
        if comparison == 'same_last_year':
            return fields.Date.to_string(base_date - relativedelta(years=1))
        if comparison == 'custom' and comparison_date_to:
            return comparison_date_to
        return None

    def _resolve_comparison_range(self, date_from_str, date_to_str, comparison, comp_date_from=None, comp_date_to=None):
        if comparison == 'none':
            return None, None
        d_from = fields.Date.from_string(date_from_str)
        d_to = fields.Date.from_string(date_to_str)
        if comparison == 'previous_period':
            delta_days = (d_to - d_from).days + 1
            prev_to = d_from - relativedelta(days=1)
            prev_from = prev_to - relativedelta(days=delta_days - 1)
            return fields.Date.to_string(prev_from), fields.Date.to_string(prev_to)
        if comparison == 'same_last_year':
            return (
                fields.Date.to_string(d_from - relativedelta(years=1)),
                fields.Date.to_string(d_to - relativedelta(years=1)),
            )
        if comparison == 'custom' and comp_date_from and comp_date_to:
            return comp_date_from, comp_date_to
        return None, None

    def _get_accounts_by_type(self, company_ids):
        accounts = self.env['account.account'].search([
            ('company_ids', 'in', company_ids),
        ], order='code asc, name asc')
        accounts_by_type = {}
        for acc in accounts:
            accounts_by_type.setdefault(acc.account_type, []).append(acc)
        return accounts_by_type

    @api.model
    def get_report_data(self, options=None):
        """Dispatch to Balance Sheet, Profit & Loss, or Cash Flow report data."""
        options = options or {}
        report_type = options.get('report_type')
        if report_type == 'profit_and_loss':
            return self._get_profit_and_loss_data(options)
        if report_type == 'cash_flow':
            return self._get_cash_flow_data(options)
        if report_type == 'trial_balance':
            return self._get_trial_balance_data(options)
        if report_type == 'general_ledger':
            return self._get_general_ledger_data(options)
        if report_type == 'partner_ledger':
            return self._get_partner_ledger_data(options)
        if report_type == 'tax_report':
            return self._get_tax_report_data(options)
        return self.get_balance_sheet_data(options)

    def _build_category_line(
        self,
        key,
        name,
        level,
        account_types,
        sign,
        accounts_by_type,
        balances,
        comp_balances,
        currency,
        has_comparison,
        extra_children=None,
    ):
        """Build a collapsible category line and its non-zero account child lines."""
        children = []
        total = 0.0
        comp_total = 0.0

        for acc_type in account_types:
            for account in accounts_by_type.get(acc_type, []):
                raw = balances.get(account.id, 0.0) * sign
                comp_raw = comp_balances.get(account.id, 0.0) * sign if has_comparison else 0.0
                total += raw
                comp_total += comp_raw
                if not currency.is_zero(raw) or (has_comparison and not currency.is_zero(comp_raw)):
                    children.append({
                        'id': f'acc_{account.id}',
                        'account_id': account.id,
                        'name': f"{account.code} {account.name}".strip(),
                        'level': level + 1,
                        'type': 'account',
                        'balance': raw,
                        'comp_balance': comp_raw if has_comparison else None,
                    })

        if extra_children:
            for extra in extra_children:
                total += extra['balance']
                if has_comparison and extra['comp_balance'] is not None:
                    comp_total += extra['comp_balance']
                if not currency.is_zero(extra['balance']) or (
                    has_comparison and extra['comp_balance'] is not None and not currency.is_zero(extra['comp_balance'])
                ):
                    children.append(extra)

        children.sort(key=lambda c: c['name'])
        return {
            'id': key,
            'name': name,
            'level': level,
            'type': 'category',
            'expandable': bool(children),
            'balance': total,
            'comp_balance': comp_total if has_comparison else None,
            'children': children,
        }

    @api.model
    def get_balance_sheet_data(self, options=None):
        """Compute the Enterprise-style Balance Sheet hierarchy and metadata."""
        self.env['account.move.line'].check_access('read')
        options = options or {}

        date_to = options.get('date_to') or fields.Date.to_string(fields.Date.context_today(self))
        target_move = options.get('target_move') or 'posted'
        if target_move not in ('posted', 'all'):
            target_move = 'posted'
        comparison = options.get('comparison') or 'none'
        comp_date_to = self._resolve_comparison_date(
            date_to, comparison, options.get('comparison_date_to')
        )
        has_comparison = bool(comp_date_to)

        company = self.env.company
        currency = company.currency_id
        company_ids = self._get_branch_company_ids()

        balances = self._compute_account_balances(date_to, target_move, company_ids)
        comp_balances = (
            self._compute_account_balances(comp_date_to, target_move, company_ids)
            if has_comparison
            else {}
        )

        accounts_by_type = self._get_accounts_by_type(company_ids)

        # Compute Current Year / Unallocated P&L (sign = -1 so profit is positive in Equity)
        pl_balance = 0.0
        pl_comp_balance = 0.0
        for acc_type in PL_ACCOUNT_TYPES:
            for acc in accounts_by_type.get(acc_type, []):
                pl_balance += balances.get(acc.id, 0.0) * -1.0
                if has_comparison:
                    pl_comp_balance += comp_balances.get(acc.id, 0.0) * -1.0

        pl_extra = [{
            'id': 'current_year_earnings',
            'account_id': False,
            'name': _('Current Year Unallocated Earnings'),
            'level': 3,
            'type': 'computed',
            'balance': pl_balance,
            'comp_balance': pl_comp_balance if has_comparison else None,
        }]

        # --- ASSETS ---
        bank_cash = self._build_category_line(
            'bank_and_cash', _('Bank and Cash'), 2, ('asset_cash',), 1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        receivable = self._build_category_line(
            'accounts_receivable', _('Accounts Receivable'), 2, ('asset_receivable',), 1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        other_current_assets = self._build_category_line(
            'other_current_assets', _('Other Current Assets'), 2,
            ('asset_current', 'asset_prepayments'), 1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        total_current_assets_bal = (
            bank_cash['balance'] + receivable['balance'] + other_current_assets['balance']
        )
        total_current_assets_comp = (
            (bank_cash['comp_balance'] + receivable['comp_balance'] + other_current_assets['comp_balance'])
            if has_comparison else None
        )

        fixed_assets = self._build_category_line(
            'fixed_assets', _('Fixed Assets'), 1, ('asset_fixed',), 1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        other_assets = self._build_category_line(
            'other_assets', _('Other Assets'), 1, ('asset_non_current',), 1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        total_assets_bal = total_current_assets_bal + fixed_assets['balance'] + other_assets['balance']
        total_assets_comp = (
            (total_current_assets_comp + fixed_assets['comp_balance'] + other_assets['comp_balance'])
            if has_comparison else None
        )

        # --- LIABILITIES & EQUITY ---
        accounts_payable = self._build_category_line(
            'accounts_payable', _('Accounts Payable'), 3, ('liability_payable',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        credit_card = self._build_category_line(
            'credit_card', _('Credit Card'), 3, ('liability_credit_card',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        current_liabilities = self._build_category_line(
            'current_liabilities', _('Current Liabilities'), 3, ('liability_current',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )

        cur_liab_children = [accounts_payable]
        if not currency.is_zero(credit_card['balance']) or (
            has_comparison and not currency.is_zero(credit_card['comp_balance'])
        ):
            cur_liab_children.append(credit_card)
        cur_liab_children.append(current_liabilities)

        total_cur_liab_bal = sum(c['balance'] for c in cur_liab_children)
        total_cur_liab_comp = (
            sum(c['comp_balance'] for c in cur_liab_children)
            if has_comparison else None
        )

        non_current_liab = self._build_category_line(
            'non_current_liabilities', _('Non-current Liabilities'), 2, ('liability_non_current',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        total_liab_bal = total_cur_liab_bal + non_current_liab['balance']
        total_liab_comp = (
            (total_cur_liab_comp + non_current_liab['comp_balance'])
            if has_comparison else None
        )

        unallocated_earnings = self._build_category_line(
            'unallocated_earnings', _('Unallocated Earnings'), 2, ('equity_unaffected',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
            extra_children=pl_extra,
        )
        retained_earnings = self._build_category_line(
            'retained_earnings', _('Retained Earnings'), 2, ('equity',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        total_equity_bal = unallocated_earnings['balance'] + retained_earnings['balance']
        total_equity_comp = (
            (unallocated_earnings['comp_balance'] + retained_earnings['comp_balance'])
            if has_comparison else None
        )

        total_liab_equity_bal = total_liab_bal + total_equity_bal
        total_liab_equity_comp = (
            (total_liab_comp + total_equity_comp)
            if has_comparison else None
        )

        lines = [
            {'id': 'sec_assets', 'name': _('Assets'), 'level': 0, 'type': 'section'},
            {'id': 'sub_current_assets', 'name': _('Current Assets'), 'level': 1, 'type': 'subsection'},
            bank_cash,
            receivable,
            other_current_assets,
            {
                'id': 'total_current_assets',
                'name': _('Total Current Assets'),
                'level': 1,
                'type': 'total',
                'balance': total_current_assets_bal,
                'comp_balance': total_current_assets_comp,
            },
            fixed_assets,
            other_assets,
            {
                'id': 'total_assets',
                'name': _('Total Assets'),
                'level': 0,
                'type': 'grand_total',
                'balance': total_assets_bal,
                'comp_balance': total_assets_comp,
            },
            {'id': 'sec_liab_equity', 'name': _('Liabilities & Equity'), 'level': 0, 'type': 'section'},
            {'id': 'sub_liabilities', 'name': _('Liabilities'), 'level': 1, 'type': 'subsection'},
            {'id': 'sub_current_liabilities', 'name': _('Current Liabilities'), 'level': 2, 'type': 'subsection'},
            *cur_liab_children,
            {
                'id': 'total_current_liabilities',
                'name': _('Total Current Liabilities'),
                'level': 2,
                'type': 'total',
                'balance': total_cur_liab_bal,
                'comp_balance': total_cur_liab_comp,
            },
            non_current_liab,
            {
                'id': 'total_liabilities',
                'name': _('Total Liabilities'),
                'level': 1,
                'type': 'total',
                'balance': total_liab_bal,
                'comp_balance': total_liab_comp,
            },
            {'id': 'sub_equity', 'name': _('Equity'), 'level': 1, 'type': 'subsection'},
            unallocated_earnings,
            retained_earnings,
            {
                'id': 'total_equity',
                'name': _('Total Equity'),
                'level': 1,
                'type': 'total',
                'balance': total_equity_bal,
                'comp_balance': total_equity_comp,
            },
            {
                'id': 'total_liab_equity',
                'name': _('Total Liabilities & Equity'),
                'level': 0,
                'type': 'grand_total',
                'balance': total_liab_equity_bal,
                'comp_balance': total_liab_equity_comp,
            },
        ]

        unposted_count = self.env['account.move'].search_count([
            ('state', '=', 'draft'),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
        ])

        return {
            'report_type': 'balance_sheet',
            'date_to': date_to,
            'comp_date_to': comp_date_to,
            'has_comparison': has_comparison,
            'target_move': target_move,
            'unposted_warning': bool(unposted_count),
            'currency': {
                'id': currency.id,
                'symbol': currency.symbol,
                'position': currency.position,
                'decimal_places': currency.decimal_places,
            },
            'lines': lines,
        }

    def _get_profit_and_loss_data(self, options=None):
        """Compute the Enterprise-style Profit and Loss report hierarchy and metadata."""
        self.env['account.move.line'].check_access('read')
        options = options or {}

        today = fields.Date.context_today(self)
        date_to = options.get('date_to') or fields.Date.to_string(today)
        date_from = options.get('date_from') or fields.Date.to_string(today.replace(month=1, day=1))
        target_move = options.get('target_move') or 'posted'
        if target_move not in ('posted', 'all'):
            target_move = 'posted'
        comparison = options.get('comparison') or 'none'
        comp_date_from, comp_date_to = self._resolve_comparison_range(
            date_from,
            date_to,
            comparison,
            options.get('comparison_date_from'),
            options.get('comparison_date_to'),
        )
        has_comparison = bool(comp_date_from and comp_date_to)

        company = self.env.company
        currency = company.currency_id
        company_ids = self._get_branch_company_ids()

        balances = self._compute_account_balances(
            date_to, target_move, company_ids, date_from=date_from, strict_range=True,
        )
        comp_balances = (
            self._compute_account_balances(
                comp_date_to, target_move, company_ids, date_from=comp_date_from, strict_range=True,
            )
            if has_comparison
            else {}
        )

        accounts_by_type = self._get_accounts_by_type(company_ids)

        revenue = self._build_category_line(
            'revenue', _('Revenue'), 0, ('income',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        revenue['is_section_style'] = True

        cost_of_sales = self._build_category_line(
            'cost_of_sales', _('Cost of Sales'), 0, ('expense_direct_cost',), 1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )

        gross_profit_bal = revenue['balance'] - cost_of_sales['balance']
        gross_profit_comp = (
            (revenue['comp_balance'] - cost_of_sales['comp_balance'])
            if has_comparison else None
        )

        expense = self._build_category_line(
            'expense', _('Expense'), 0, ('expense', 'expense_depreciation'), 1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        expense['is_section_style'] = True

        net_operating_bal = gross_profit_bal - expense['balance']
        net_operating_comp = (
            (gross_profit_comp - expense['comp_balance'])
            if has_comparison else None
        )

        other_income = self._build_category_line(
            'other_income', _('Other Income'), 0, ('income_other',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        other_expense = self._build_category_line(
            'other_expense', _('Other Expense'), 0, (), 1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )

        net_other_bal = other_income['balance'] - other_expense['balance']
        net_other_comp = (
            (other_income['comp_balance'] - other_expense['comp_balance'])
            if has_comparison else None
        )

        net_income_bal = net_operating_bal + net_other_bal
        net_income_comp = (
            (net_operating_comp + net_other_comp)
            if has_comparison else None
        )

        lines = [
            revenue,
            cost_of_sales,
            {
                'id': 'gross_profit',
                'name': _('Gross Profit'),
                'level': 0,
                'type': 'total',
                'balance': gross_profit_bal,
                'comp_balance': gross_profit_comp,
            },
            expense,
            {
                'id': 'net_operating_income',
                'name': _('Net Operating Income'),
                'level': 0,
                'type': 'total',
                'balance': net_operating_bal,
                'comp_balance': net_operating_comp,
            },
            other_income,
            other_expense,
            {
                'id': 'net_other_income',
                'name': _('Net Other Income'),
                'level': 0,
                'type': 'total',
                'balance': net_other_bal,
                'comp_balance': net_other_comp,
            },
            {
                'id': 'net_income',
                'name': _('Net Income'),
                'level': 0,
                'type': 'grand_total',
                'is_section_style': True,
                'balance': net_income_bal,
                'comp_balance': net_income_comp,
            },
        ]

        unposted_count = self.env['account.move'].search_count([
            ('state', '=', 'draft'),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
        ])

        return {
            'report_type': 'profit_and_loss',
            'date_from': date_from,
            'date_to': date_to,
            'comp_date_from': comp_date_from,
            'comp_date_to': comp_date_to,
            'has_comparison': has_comparison,
            'target_move': target_move,
            'unposted_warning': bool(unposted_count),
            'currency': {
                'id': currency.id,
                'symbol': currency.symbol,
                'position': currency.position,
                'decimal_places': currency.decimal_places,
            },
            'lines': lines,
        }

    def _get_cash_flow_data(self, options=None):
        """Compute the Enterprise-style Indirect Cash Flow Statement."""
        self.env['account.move.line'].check_access('read')
        options = options or {}

        today = fields.Date.context_today(self)
        date_to = options.get('date_to') or fields.Date.to_string(today)
        date_from = options.get('date_from') or fields.Date.to_string(today.replace(day=1))
        target_move = options.get('target_move') or 'posted'
        if target_move not in ('posted', 'all'):
            target_move = 'posted'

        comparison = options.get('comparison') or 'none'
        comp_date_from, comp_date_to = self._resolve_comparison_range(
            date_from,
            date_to,
            comparison,
            options.get('comparison_date_from'),
            options.get('comparison_date_to'),
        )
        has_comparison = bool(comp_date_from and comp_date_to)

        company = self.env.company
        currency = company.currency_id
        company_ids = self._get_branch_company_ids()
        accounts_by_type = self._get_accounts_by_type(company_ids)

        # Period movements [date_from, date_to]
        balances = self._compute_account_balances(
            date_to, target_move, company_ids, date_from=date_from, strict_range=True,
        )
        comp_balances = (
            self._compute_account_balances(
                comp_date_to, target_move, company_ids, date_from=comp_date_from, strict_range=True,
            )
            if has_comparison else {}
        )

        # Cash balances at beginning (before date_from) and end (up to date_to)
        day_before_from = fields.Date.to_string(fields.Date.from_string(date_from) - relativedelta(days=1))
        beg_balances = self._compute_account_balances(day_before_from, target_move, company_ids)
        end_balances = self._compute_account_balances(date_to, target_move, company_ids)

        comp_beg_balances = {}
        comp_end_balances = {}
        if has_comparison:
            comp_day_before = fields.Date.to_string(
                fields.Date.from_string(comp_date_from) - relativedelta(days=1)
            )
            comp_beg_balances = self._compute_account_balances(comp_day_before, target_move, company_ids)
            comp_end_balances = self._compute_account_balances(comp_date_to, target_move, company_ids)

        def _sum_types(bal_map, acc_types, sign):
            total = 0.0
            for t in acc_types:
                for acc in accounts_by_type.get(t, []):
                    total += bal_map.get(acc.id, 0.0) * sign
            return total

        # 1. Operating Activities
        net_profit_bal = _sum_types(balances, PL_ACCOUNT_TYPES, -1.0)
        net_profit_comp = _sum_types(comp_balances, PL_ACCOUNT_TYPES, -1.0) if has_comparison else None

        depreciation = self._build_category_line(
            'cf_depreciation', _('Depreciation and amortisation'), 2, ('expense_depreciation',), 1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        total_adjustments_bal = depreciation['balance']
        total_adjustments_comp = depreciation['comp_balance'] if has_comparison else None

        trade_receivables = self._build_category_line(
            'cf_trade_receivables', _('Trade receivables'), 2, ('asset_receivable',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        other_receivables = self._build_category_line(
            'cf_other_receivables', _('Other receivables & prepayments'), 2,
            ('asset_current', 'asset_prepayments'), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        trade_payables = self._build_category_line(
            'cf_trade_payables', _('Trade payables'), 2, ('liability_payable', 'liability_credit_card'), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        other_payables = self._build_category_line(
            'cf_other_payables', _('Other payables & current liabilities'), 2, ('liability_current',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )

        working_cap_bal = (
            trade_receivables['balance']
            + other_receivables['balance']
            + trade_payables['balance']
            + other_payables['balance']
        )
        working_cap_comp = (
            (
                trade_receivables['comp_balance']
                + other_receivables['comp_balance']
                + trade_payables['comp_balance']
                + other_payables['comp_balance']
            )
            if has_comparison else None
        )

        operating_bal = net_profit_bal + total_adjustments_bal + working_cap_bal
        operating_comp = (
            (net_profit_comp + total_adjustments_comp + working_cap_comp)
            if has_comparison else None
        )

        # 2. Investing Activities
        # Adjust Fixed Assets for depreciation add-back so net PPE purchase/disposal is accurate
        purchase_ppe = self._build_category_line(
            'cf_purchase_ppe', _('Purchase of property, plant and equipment'), 1, ('asset_fixed',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        if not currency.is_zero(depreciation['balance']):
            purchase_ppe['balance'] -= depreciation['balance']
        if has_comparison and depreciation['comp_balance'] is not None and not currency.is_zero(depreciation['comp_balance']):
            purchase_ppe['comp_balance'] -= depreciation['comp_balance']

        other_investing = self._build_category_line(
            'cf_other_investing', _('Purchase of other non-current assets'), 1, ('asset_non_current',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        investing_bal = purchase_ppe['balance'] + other_investing['balance']
        investing_comp = (
            (purchase_ppe['comp_balance'] + other_investing['comp_balance'])
            if has_comparison else None
        )

        # 3. Financing Activities
        borrowings = self._build_category_line(
            'cf_borrowings', _('Proceeds from / repayment of borrowings'), 1, ('liability_non_current',), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        equity_financing = self._build_category_line(
            'cf_equity', _('Issuance of equity & capital movements'), 1, ('equity', 'equity_unaffected'), -1.0,
            accounts_by_type, balances, comp_balances, currency, has_comparison,
        )
        financing_bal = borrowings['balance'] + equity_financing['balance']
        financing_comp = (
            (borrowings['comp_balance'] + equity_financing['comp_balance'])
            if has_comparison else None
        )

        # 4. Cash at Beginning, Cash at End, Variation & Not Reconciled Yet
        cash_beg_line = self._build_category_line(
            'cf_cash_beginning', _('Cash and cash equivalents at beginning'), 0, ('asset_cash',), 1.0,
            accounts_by_type, beg_balances, comp_beg_balances, currency, has_comparison,
        )
        cash_beg_line['is_section_style'] = True

        cash_end_line = self._build_category_line(
            'cf_cash_end', _('Cash and cash equivalents at end'), 0, ('asset_cash',), 1.0,
            accounts_by_type, end_balances, comp_end_balances, currency, has_comparison,
        )
        cash_end_line['is_section_style'] = True

        variation_bal = cash_end_line['balance'] - cash_beg_line['balance']
        variation_comp = (
            (cash_end_line['comp_balance'] - cash_beg_line['comp_balance'])
            if has_comparison else None
        )

        computed_cf_bal = operating_bal + investing_bal + financing_bal
        not_reconciled_bal = variation_bal - computed_cf_bal
        not_reconciled_comp = (
            (variation_comp - (operating_comp + investing_comp + financing_comp))
            if has_comparison else None
        )

        def _zero_line(line_id, name, level=2):
            return {
                'id': line_id,
                'name': name,
                'level': level,
                'type': 'category',
                'expandable': False,
                'balance': 0.0,
                'comp_balance': 0.0 if has_comparison else None,
                'children': [],
            }

        lines = [
            {'id': 'sec_cf_operating', 'name': _('Cash Flows from operating activities'), 'level': 0, 'type': 'section'},
            {
                'id': 'cf_net_profit',
                'name': _('Net Profit'),
                'level': 1,
                'type': 'total',
                'balance': net_profit_bal,
                'comp_balance': net_profit_comp,
            },
            {'id': 'sub_cf_adjustments', 'name': _('Adjustments to reconcile net profit/(loss) to net cash flows:'), 'level': 1, 'type': 'subsection'},
            depreciation,
            _zero_line('cf_provisions', _('Provisions'), 2),
            _zero_line('cf_gain_loss_ppe', _('Gain (-)/Loss (+) on sale of property, plant and equipment'), 2),
            _zero_line('cf_unrealized_fx', _('Unrealized FX Gain (-)/Loss (+)'), 2),
            {
                'id': 'cf_total_adjustments',
                'name': _('Total Adjustments to reconcile net profit/(loss) to net cash flows:'),
                'level': 1,
                'type': 'total',
                'balance': total_adjustments_bal,
                'comp_balance': total_adjustments_comp,
            },
            {'id': 'sub_cf_working_cap', 'name': _('Working capital adjustments'), 'level': 1, 'type': 'subsection'},
            trade_receivables,
            other_receivables,
            trade_payables,
            other_payables,
            {
                'id': 'cf_total_working_cap',
                'name': _('Total Working capital adjustments'),
                'level': 1,
                'type': 'total',
                'balance': working_cap_bal,
                'comp_balance': working_cap_comp,
            },
            {
                'id': 'cf_total_operating',
                'name': _('Total Cash Flows from operating activities'),
                'level': 0,
                'type': 'total',
                'balance': operating_bal,
                'comp_balance': operating_comp,
            },
            {'id': 'sec_cf_investing', 'name': _('Cash Flows from investing activities'), 'level': 0, 'type': 'section'},
            purchase_ppe,
            other_investing,
            {
                'id': 'cf_total_investing',
                'name': _('Total Cash Flows from investing activities'),
                'level': 0,
                'type': 'total',
                'balance': investing_bal,
                'comp_balance': investing_comp,
            },
            {'id': 'sec_cf_financing', 'name': _('Cash Flows from financing activities'), 'level': 0, 'type': 'section'},
            borrowings,
            equity_financing,
            {
                'id': 'cf_total_financing',
                'name': _('Total Cash Flows from financing activities'),
                'level': 0,
                'type': 'total',
                'balance': financing_bal,
                'comp_balance': financing_comp,
            },
            {
                'id': 'cf_not_reconciled',
                'name': _('Not reconciled yet'),
                'level': 0,
                'type': 'grand_total',
                'is_section_style': True,
                'balance': not_reconciled_bal,
                'comp_balance': not_reconciled_comp,
            },
            {
                'id': 'cf_cash_flow_total',
                'name': _('CASH FLOW'),
                'level': 0,
                'type': 'grand_total',
                'is_section_style': True,
                'balance': variation_bal,
                'comp_balance': variation_comp,
            },
            cash_beg_line,
            {
                'id': 'cf_variation',
                'name': _('Variation'),
                'level': 1,
                'type': 'total',
                'balance': variation_bal,
                'comp_balance': variation_comp,
            },
            cash_end_line,
        ]

        unposted_count = self.env['account.move'].search_count([
            ('state', '=', 'draft'),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
        ])

        return {
            'report_type': 'cash_flow',
            'date_from': date_from,
            'date_to': date_to,
            'comp_date_from': comp_date_from,
            'comp_date_to': comp_date_to,
            'has_comparison': has_comparison,
            'target_move': target_move,
            'unposted_warning': bool(unposted_count),
            'currency': {
                'id': currency.id,
                'symbol': currency.symbol,
                'position': currency.position,
                'decimal_places': currency.decimal_places,
            },
            'lines': lines,
        }

    def _get_trial_balance_data(self, options=None):
        """Compute the Enterprise-style Trial Balance (Initial Balance, Period Debit/Credit, End Balance)."""
        self.env['account.move.line'].check_access('read')
        options = options or {}

        today = fields.Date.context_today(self)
        date_to = options.get('date_to') or fields.Date.to_string(today)
        date_from = options.get('date_from') or fields.Date.to_string(today.replace(day=1))
        target_move = options.get('target_move') or 'posted'
        if target_move not in ('posted', 'all'):
            target_move = 'posted'

        company = self.env.company
        currency = company.currency_id
        company_ids = self._get_branch_company_ids()

        day_before_from = fields.Date.to_string(fields.Date.from_string(date_from) - relativedelta(days=1))
        initial_map = self._compute_account_debit_credit_balance(
            day_before_from, target_move, company_ids, date_from=False, strict_range=False,
        )
        period_map = self._compute_account_debit_credit_balance(
            date_to, target_move, company_ids, date_from=date_from, strict_range=True,
        )

        accounts = self.env['account.account'].search([
            ('company_ids', 'in', company_ids),
        ], order='code asc, name asc')

        lines = []
        total_init = 0.0
        total_debit = 0.0
        total_credit = 0.0
        total_end = 0.0

        for acc in accounts:
            init_bal = initial_map.get(acc.id, {}).get('balance', 0.0)
            debit = period_map.get(acc.id, {}).get('debit', 0.0)
            credit = period_map.get(acc.id, {}).get('credit', 0.0)
            end_bal = init_bal + debit - credit

            if (
                currency.is_zero(init_bal)
                and currency.is_zero(debit)
                and currency.is_zero(credit)
                and currency.is_zero(end_bal)
            ):
                continue

            total_init += init_bal
            total_debit += debit
            total_credit += credit
            total_end += end_bal

            lines.append({
                'id': f'tb_acc_{acc.id}',
                'account_id': acc.id,
                'name': f"{acc.code} {acc.name}".strip(),
                'level': 0,
                'type': 'account',
                'init_balance': init_bal,
                'debit': debit,
                'credit': credit,
                'end_balance': end_bal,
            })

        lines.append({
            'id': 'tb_total',
            'name': _('Total'),
            'level': 0,
            'type': 'grand_total',
            'init_balance': total_init,
            'debit': total_debit,
            'credit': total_credit,
            'end_balance': total_end,
        })

        unposted_count = self.env['account.move'].search_count([
            ('state', '=', 'draft'),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
        ])

        return {
            'report_type': 'trial_balance',
            'company_name': ', '.join(self.env['res.company'].browse(company_ids).mapped('name')),
            'date_from': date_from,
            'date_to': date_to,
            'has_comparison': False,
            'target_move': target_move,
            'unposted_warning': bool(unposted_count),
            'currency': {
                'id': currency.id,
                'symbol': currency.symbol,
                'position': currency.position,
                'decimal_places': currency.decimal_places,
            },
            'lines': lines,
        }

    def _get_general_ledger_data(self, options=None):
        """Compute the Enterprise-style General Ledger with expandable account move lines."""
        self.env['account.move.line'].check_access('read')
        options = options or {}

        today = fields.Date.context_today(self)
        date_to = options.get('date_to') or fields.Date.to_string(today)
        date_from = options.get('date_from') or fields.Date.to_string(today.replace(day=1))
        target_move = options.get('target_move') or 'posted'
        if target_move not in ('posted', 'all'):
            target_move = 'posted'

        company = self.env.company
        currency = company.currency_id
        company_ids = self._get_branch_company_ids()

        day_before_from = fields.Date.to_string(fields.Date.from_string(date_from) - relativedelta(days=1))
        initial_map = self._compute_account_debit_credit_balance(
            day_before_from, target_move, company_ids, date_from=False, strict_range=False,
        )

        aml_domain = [
            ('date', '>=', date_from),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
            ('display_type', 'not in', ('line_section', 'line_note')),
        ]
        if target_move == 'posted':
            aml_domain.append(('parent_state', '=', 'posted'))
        else:
            aml_domain.append(('parent_state', '!=', 'cancel'))

        move_lines = self.env['account.move.line'].search(
            aml_domain, order='date asc, move_id asc, id asc',
        )
        aml_by_account = {}
        for aml in move_lines:
            aml_by_account.setdefault(aml.account_id.id, []).append(aml)

        accounts = self.env['account.account'].search([
            ('company_ids', 'in', company_ids),
        ], order='code asc, name asc')

        lines = []
        total_debit = 0.0
        total_credit = 0.0
        total_balance = 0.0

        for acc in accounts:
            init_vals = initial_map.get(acc.id, {})
            init_debit = init_vals.get('debit', 0.0)
            init_credit = init_vals.get('credit', 0.0)
            init_bal = init_vals.get('balance', 0.0)
            acc_lines = aml_by_account.get(acc.id, [])

            period_debit = sum(l.debit for l in acc_lines)
            period_credit = sum(l.credit for l in acc_lines)
            end_bal = init_bal + period_debit - period_credit

            if (
                currency.is_zero(init_bal)
                and currency.is_zero(period_debit)
                and currency.is_zero(period_credit)
                and not acc_lines
            ):
                continue

            total_debit += period_debit
            total_credit += period_credit
            total_balance += end_bal

            children = []
            running_bal = init_bal
            if not currency.is_zero(init_bal):
                children.append({
                    'id': f'gl_init_{acc.id}',
                    'account_id': acc.id,
                    'name': _('Initial Balance'),
                    'date': '',
                    'partner': '',
                    'currency_label': '',
                    'level': 1,
                    'type': 'initial_balance',
                    'debit': init_debit,
                    'credit': init_credit,
                    'balance': init_bal,
                })

            for aml in acc_lines:
                running_bal += aml.debit - aml.credit
                curr_label = ''
                if aml.currency_id and aml.currency_id != currency and not aml.currency_id.is_zero(aml.amount_currency):
                    curr_label = f"{aml.amount_currency:,.{aml.currency_id.decimal_places}f} {aml.currency_id.symbol}"
                move_name = aml.move_id.name or ''
                label = aml.name or ''
                display_label = f"{move_name} - {label}" if label and label != move_name else (move_name or label)
                children.append({
                    'id': f'gl_aml_{aml.id}',
                    'move_id': aml.move_id.id,
                    'account_id': acc.id,
                    'name': display_label,
                    'date': fields.Date.to_string(aml.date),
                    'partner': aml.partner_id.name or '',
                    'currency_label': curr_label,
                    'level': 1,
                    'type': 'move_line',
                    'debit': aml.debit,
                    'credit': aml.credit,
                    'balance': running_bal,
                })

            lines.append({
                'id': f'gl_acc_{acc.id}',
                'account_id': acc.id,
                'name': f"{acc.code} {acc.name}".strip(),
                'date': '',
                'partner': '',
                'currency_label': '',
                'level': 0,
                'type': 'category',
                'expandable': bool(children),
                'debit': period_debit,
                'credit': period_credit,
                'balance': end_bal,
                'children': children,
            })

        lines.append({
            'id': 'gl_total',
            'name': _('Total General Ledger'),
            'date': '',
            'partner': '',
            'currency_label': '',
            'level': 0,
            'type': 'grand_total',
            'debit': total_debit,
            'credit': total_credit,
            'balance': total_balance,
        })

        unposted_count = self.env['account.move'].search_count([
            ('state', '=', 'draft'),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
        ])

        return {
            'report_type': 'general_ledger',
            'company_name': ', '.join(self.env['res.company'].browse(company_ids).mapped('name')),
            'date_from': date_from,
            'date_to': date_to,
            'has_comparison': False,
            'target_move': target_move,
            'unposted_warning': bool(unposted_count),
            'currency': {
                'id': currency.id,
                'symbol': currency.symbol,
                'position': currency.position,
                'decimal_places': currency.decimal_places,
            },
            'lines': lines,
        }

    @api.model
    def action_open_journal_entry(self, move_id):
        """Open account.move form view for a clicked General Ledger line."""
        self.env['account.move'].check_access('read')
        move = self.env['account.move'].browse(move_id)
        return {
            'type': 'ir.actions.act_window',
            'name': move.display_name,
            'res_model': 'account.move',
            'res_id': move_id,
            'view_mode': 'form',
            'views': [[False, 'form']],
        }

    def _get_partner_ledger_account_types(self, partner_account_type):
        if partner_account_type == 'customer':
            return ('asset_receivable',)
        if partner_account_type == 'supplier':
            return ('liability_payable',)
        return ('asset_receivable', 'liability_payable')

    def _get_partner_ledger_data(self, options=None):
        """Compute the Enterprise-style Partner Ledger with expandable partner move lines."""
        self.env['account.move.line'].check_access('read')
        options = options or {}

        today = fields.Date.context_today(self)
        date_to = options.get('date_to') or fields.Date.to_string(today)
        date_from = options.get('date_from') or fields.Date.to_string(today.replace(day=1))
        target_move = options.get('target_move') or 'posted'
        if target_move not in ('posted', 'all'):
            target_move = 'posted'
        partner_account_type = options.get('partner_account_type') or 'customer_supplier'
        account_types = self._get_partner_ledger_account_types(partner_account_type)
        include_reconciled = options.get('include_reconciled', True)

        company = self.env.company
        currency = company.currency_id
        company_ids = self._get_branch_company_ids()

        accounts = self.env['account.account'].search([
            ('company_ids', 'in', company_ids),
            ('account_type', 'in', account_types),
        ])
        account_ids = accounts.ids

        # Initial balances per partner before date_from
        initial_map = {}
        if account_ids:
            day_before_from = fields.Date.to_string(fields.Date.from_string(date_from) - relativedelta(days=1))
            init_ctx = {
                'date_from': False,
                'date_to': day_before_from,
                'state': target_move,
                'strict_range': False,
                'company_id': company.id,
            }
            aml_init = self.env['account.move.line'].with_context(**init_ctx)
            aml_init.flush_model()
            tables, where_clause, where_params = aml_init._query_get(
                domain=[('account_id', 'in', account_ids)]
            )
            tables = tables.replace('"', '') if tables else 'account_move_line'
            where_sql = f"WHERE {where_clause}" if where_clause.strip() else ""
            query = f"""
                SELECT partner_id,
                       COALESCE(SUM(debit), 0) AS debit,
                       COALESCE(SUM(credit), 0) AS credit,
                       COALESCE(SUM(debit), 0) - COALESCE(SUM(credit), 0) AS balance
                FROM {tables}
                {where_sql}
                GROUP BY partner_id
            """
            self.env.cr.execute(query, tuple(where_params))
            for row in self.env.cr.dictfetchall():
                initial_map[row['partner_id'] or 0] = {
                    'debit': row['debit'],
                    'credit': row['credit'],
                    'balance': row['balance'],
                }

        aml_domain = [
            ('account_id', 'in', account_ids),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
            ('display_type', 'not in', ('line_section', 'line_note')),
        ]
        if target_move == 'posted':
            aml_domain.append(('parent_state', '=', 'posted'))
        else:
            aml_domain.append(('parent_state', '!=', 'cancel'))
        if not include_reconciled:
            aml_domain.append(('reconciled', '=', False))

        move_lines = self.env['account.move.line'].search(
            aml_domain, order='date asc, move_id asc, id asc',
        ) if account_ids else self.env['account.move.line']

        aml_by_partner = {}
        for aml in move_lines:
            aml_by_partner.setdefault(aml.partner_id.id or 0, []).append(aml)

        partner_ids = sorted(set(initial_map.keys()) | set(aml_by_partner.keys()))
        real_partner_ids = [pid for pid in partner_ids if pid]
        partners = {p.id: p for p in self.env['res.partner'].browse(real_partner_ids)}

        # Sort partners alphabetically, Unknown Partner last
        sorted_pids = sorted(
            partner_ids,
            key=lambda pid: (0 if pid else 1, (partners[pid].name or '').lower() if pid else 'zzz'),
        )

        lines = [{
            'id': 'pl_header',
            'name': _('Partner Ledger'),
            'level': 0,
            'type': 'subsection',
        }]
        total_debit = 0.0
        total_credit = 0.0
        total_balance = 0.0

        for pid in sorted_pids:
            init_vals = initial_map.get(pid, {})
            init_debit = init_vals.get('debit', 0.0)
            init_credit = init_vals.get('credit', 0.0)
            init_bal = init_vals.get('balance', 0.0)
            p_lines = aml_by_partner.get(pid, [])

            period_debit = sum(l.debit for l in p_lines)
            period_credit = sum(l.credit for l in p_lines)
            end_bal = init_bal + period_debit - period_credit

            if (
                currency.is_zero(init_bal)
                and currency.is_zero(period_debit)
                and currency.is_zero(period_credit)
                and not p_lines
            ):
                continue

            total_debit += period_debit
            total_credit += period_credit
            total_balance += end_bal

            children = []
            running_bal = init_bal
            if not currency.is_zero(init_bal):
                children.append({
                    'id': f'pl_init_{pid}',
                    'partner_id': pid or False,
                    'name': _('Initial Balance'),
                    'journal': '',
                    'account': '',
                    'date': '',
                    'due_date': '',
                    'matching': '',
                    'currency_label': '',
                    'level': 1,
                    'type': 'initial_balance',
                    'debit': init_debit,
                    'credit': init_credit,
                    'balance': init_bal,
                })

            for aml in p_lines:
                running_bal += aml.debit - aml.credit
                curr_label = ''
                if aml.currency_id and aml.currency_id != currency and not aml.currency_id.is_zero(aml.amount_currency):
                    curr_label = f"{aml.amount_currency:,.{aml.currency_id.decimal_places}f} {aml.currency_id.symbol}"
                move_name = aml.move_id.name or ''
                label = aml.name or ''
                display_label = f"{move_name} - {label}" if label and label != move_name else (move_name or label)
                children.append({
                    'id': f'pl_aml_{aml.id}',
                    'move_id': aml.move_id.id,
                    'partner_id': pid or False,
                    'name': display_label,
                    'journal': aml.journal_id.code or '',
                    'account': aml.account_id.code or '',
                    'date': fields.Date.to_string(aml.date),
                    'due_date': fields.Date.to_string(aml.date_maturity) if aml.date_maturity else '',
                    'matching': aml.matching_number or '',
                    'currency_label': curr_label,
                    'level': 1,
                    'type': 'move_line',
                    'debit': aml.debit,
                    'credit': aml.credit,
                    'balance': running_bal,
                })

            partner_name = partners[pid].name if pid else _('Unknown Partner')
            lines.append({
                'id': f'pl_partner_{pid}',
                'partner_id': pid or False,
                'name': partner_name,
                'journal': '',
                'account': '',
                'date': '',
                'due_date': '',
                'matching': '',
                'currency_label': '',
                'level': 0,
                'type': 'category',
                'expandable': bool(children),
                'debit': period_debit,
                'credit': period_credit,
                'balance': end_bal,
                'children': children,
            })

        lines.append({
            'id': 'pl_total',
            'name': _('Total Partner Ledger'),
            'journal': '',
            'account': '',
            'date': '',
            'due_date': '',
            'matching': '',
            'currency_label': '',
            'level': 0,
            'type': 'grand_total',
            'debit': total_debit,
            'credit': total_credit,
            'balance': total_balance,
        })

        unposted_count = self.env['account.move'].search_count([
            ('state', '=', 'draft'),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
        ])

        return {
            'report_type': 'partner_ledger',
            'company_name': ', '.join(self.env['res.company'].browse(company_ids).mapped('name')),
            'date_from': date_from,
            'date_to': date_to,
            'has_comparison': False,
            'target_move': target_move,
            'partner_account_type': partner_account_type,
            'unposted_warning': bool(unposted_count),
            'currency': {
                'id': currency.id,
                'symbol': currency.symbol,
                'position': currency.position,
                'decimal_places': currency.decimal_places,
            },
            'lines': lines,
        }

    @api.model
    def action_open_partner_items(self, partner_id, options=None):
        """Open account.move.line list filtered for the clicked partner and report options."""
        self.env['account.move.line'].check_access('read')
        options = options or {}
        date_from = options.get('date_from')
        date_to = options.get('date_to') or fields.Date.to_string(fields.Date.context_today(self))
        target_move = options.get('target_move') or 'posted'
        partner_account_type = options.get('partner_account_type') or 'customer_supplier'
        account_types = self._get_partner_ledger_account_types(partner_account_type)
        company_ids = self._get_branch_company_ids()
        partner = self.env['res.partner'].browse(partner_id)

        domain = [
            ('partner_id', '=', partner_id),
            ('account_id.account_type', 'in', account_types),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
            ('display_type', 'not in', ('line_section', 'line_note')),
        ]
        if date_from:
            domain.append(('date', '>=', date_from))
        if target_move == 'posted':
            domain.append(('parent_state', '=', 'posted'))
        else:
            domain.append(('parent_state', '!=', 'cancel'))

        return {
            'type': 'ir.actions.act_window',
            'name': _('Journal Items - %s', partner.display_name),
            'res_model': 'account.move.line',
            'view_mode': 'list,form',
            'views': [[False, 'list'], [False, 'form']],
            'domain': domain,
            'context': {'search_default_partner_id': partner_id},
        }

    def _get_tax_report_data(self, options=None):
        """Compute the Enterprise-style Tax Report (Sales & Purchases tax breakdown)."""
        self.env['account.move.line'].check_access('read')
        options = options or {}

        today = fields.Date.context_today(self)
        date_to = options.get('date_to') or fields.Date.to_string(today)
        date_from = options.get('date_from') or fields.Date.to_string(today.replace(day=1))
        target_move = options.get('target_move') or 'posted'
        if target_move not in ('posted', 'all'):
            target_move = 'posted'

        company = self.env.company
        currency = company.currency_id
        company_ids = self._get_branch_company_ids()

        tax_report_model = self.env['report.accounting_pdf_reports.report_tax']
        tax_lines_dict = tax_report_model.get_lines({
            'date_from': date_from,
            'date_to': date_to,
            'target_move': target_move,
            'used_context': {
                'date_from': date_from,
                'date_to': date_to,
                'state': target_move,
                'strict_range': True,
                'company_id': company.id,
            },
        })

        all_taxes = {
            t.id: t for t in self.env['account.tax'].search([
                ('company_id', 'in', company_ids),
            ])
        }

        def _build_tax_section(section_key, section_title, total_title, tax_type):
            entries = tax_lines_dict.get(tax_type, [])
            tax_rows = []
            sec_total = 0.0
            sec_exempt = 0.0
            sec_non_taxable = 0.0
            sec_taxable = 0.0
            sec_tax = 0.0

            # Map by name to link back to account.tax for rate & drill-down
            taxes_by_name = {
                t.name: t for t in all_taxes.values() if t.type_tax_use == tax_type
            }
            for idx, item in enumerate(entries):
                net_val = item.get('net', 0.0) or 0.0
                tax_val = item.get('tax', 0.0) or 0.0
                if currency.is_zero(net_val) and currency.is_zero(tax_val):
                    continue
                tax_rec = taxes_by_name.get(item.get('name'))
                is_zero_rate = bool(tax_rec and tax_rec.amount_type == 'percent' and tax_rec.amount == 0.0)
                exempt_val = net_val if is_zero_rate else 0.0
                taxable_val = 0.0 if is_zero_rate else net_val
                rate_str = (
                    f"{tax_rec.amount:g}%"
                    if tax_rec and tax_rec.amount_type == 'percent'
                    else ''
                )

                sec_total += net_val
                sec_exempt += exempt_val
                sec_taxable += taxable_val
                sec_tax += tax_val

                tax_rows.append({
                    'id': f'tax_{tax_type}_{tax_rec.id if tax_rec else idx}',
                    'tax_id': tax_rec.id if tax_rec else False,
                    'tax_type': tax_type,
                    'name': item.get('name') or _('Undefined'),
                    'level': 1,
                    'type': 'tax_line',
                    'total_amount': net_val,
                    'exempt': exempt_val,
                    'non_taxable': 0.0,
                    'taxable': taxable_val,
                    'tax_rate': rate_str,
                    'tax': tax_val,
                })

            return [
                {
                    'id': f'sec_{section_key}',
                    'name': section_title,
                    'level': 0,
                    'type': 'section',
                    'total_amount': sec_total,
                    'exempt': sec_exempt,
                    'non_taxable': sec_non_taxable,
                    'taxable': sec_taxable,
                    'tax_rate': '',
                    'tax': sec_tax,
                },
                *tax_rows,
                {
                    'id': f'total_{section_key}',
                    'name': total_title,
                    'level': 0,
                    'type': 'total',
                    'total_amount': sec_total,
                    'exempt': sec_exempt,
                    'non_taxable': sec_non_taxable,
                    'taxable': sec_taxable,
                    'tax_rate': '',
                    'tax': sec_tax,
                },
            ], sec_tax

        sale_rows, sale_tax = _build_tax_section('sales', _('Sales'), _('Total Sales'), 'sale')
        purchase_rows, purchase_tax = _build_tax_section('purchases', _('Purchases'), _('Total Purchases'), 'purchase')

        lines = [
            *sale_rows,
            *purchase_rows,
            {
                'id': 'tax_net_payable',
                'name': _('Net Tax Payable / (Refundable)'),
                'level': 0,
                'type': 'grand_total',
                'is_section_style': True,
                'total_amount': None,
                'exempt': None,
                'non_taxable': None,
                'taxable': None,
                'tax_rate': '',
                'tax': sale_tax - purchase_tax,
            },
        ]

        unposted_count = self.env['account.move'].search_count([
            ('state', '=', 'draft'),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
        ])

        return {
            'report_type': 'tax_report',
            'date_from': date_from,
            'date_to': date_to,
            'has_comparison': False,
            'target_move': target_move,
            'unposted_warning': bool(unposted_count),
            'currency': {
                'id': currency.id,
                'symbol': currency.symbol,
                'position': currency.position,
                'decimal_places': currency.decimal_places,
            },
            'lines': lines,
        }

    @api.model
    def action_open_tax_items(self, tax_id, options=None):
        """Open account.move.line list filtered for the clicked tax and period."""
        self.env['account.move.line'].check_access('read')
        options = options or {}
        date_from = options.get('date_from')
        date_to = options.get('date_to') or fields.Date.to_string(fields.Date.context_today(self))
        target_move = options.get('target_move') or 'posted'
        company_ids = self._get_branch_company_ids()
        tax = self.env['account.tax'].browse(tax_id)

        domain = [
            '|', ('tax_ids', 'in', [tax_id]), ('tax_line_id', '=', tax_id),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
            ('display_type', 'not in', ('line_section', 'line_note')),
        ]
        if date_from:
            domain.append(('date', '>=', date_from))
        if target_move == 'posted':
            domain.append(('parent_state', '=', 'posted'))
        else:
            domain.append(('parent_state', '!=', 'cancel'))

        return {
            'type': 'ir.actions.act_window',
            'name': _('Tax Items - %s', tax.display_name),
            'res_model': 'account.move.line',
            'view_mode': 'list,form',
            'views': [[False, 'list'], [False, 'form']],
            'domain': domain,
        }

    @api.model
    def action_close_tax_period(self, options=None):
        """Open the Tax Closing wizard from accounting_pdf_reports."""
        self.env['account.move.line'].check_access('read')
        options = options or {}
        today = fields.Date.context_today(self)
        date_from = options.get('date_from') or fields.Date.to_string(today.replace(day=1))
        date_to = options.get('date_to') or fields.Date.to_string(today)
        wizard = self.env['account.tax.report.wizard'].create({
            'period': 'custom',
            'date_from': date_from,
            'date_to': date_to,
            'target_move': options.get('target_move') or 'posted',
        })
        return wizard.action_open_tax_closing()

    @api.model
    def action_open_journal_items(self, account_id, options=None):
        """Open account.move.line list filtered for the clicked account and report options."""
        self.env['account.move.line'].check_access('read')
        options = options or {}
        report_type = options.get('report_type') or 'balance_sheet'
        date_from = options.get('date_from')
        date_to = options.get('date_to') or fields.Date.to_string(fields.Date.context_today(self))
        target_move = options.get('target_move') or 'posted'
        company_ids = self._get_branch_company_ids()
        account = self.env['account.account'].browse(account_id)

        domain = [
            ('account_id', '=', account_id),
            ('date', '<=', date_to),
            ('company_id', 'in', company_ids),
            ('display_type', 'not in', ('line_section', 'line_note')),
        ]
        if report_type in ('profit_and_loss', 'cash_flow', 'trial_balance', 'general_ledger') and date_from:
            domain.append(('date', '>=', date_from))
        if target_move == 'posted':
            domain.append(('parent_state', '=', 'posted'))
        else:
            domain.append(('parent_state', '!=', 'cancel'))

        return {
            'type': 'ir.actions.act_window',
            'name': _('Journal Items - %s', account.display_name),
            'res_model': 'account.move.line',
            'view_mode': 'list,form',
            'views': [[False, 'list'], [False, 'form']],
            'domain': domain,
            'context': {'search_default_account_id': account_id},
        }

    @api.model
    def action_print_pdf(self, options=None):
        """Print the Balance Sheet PDF using accounting_pdf_reports."""
        self.env['account.move.line'].check_access('read')
        options = options or {}
        report_type = options.get('report_type') or 'balance_sheet'
        today = fields.Date.context_today(self)
        date_to = options.get('date_to') or fields.Date.to_string(today)
        date_from = options.get('date_from') or fields.Date.to_string(today.replace(month=1, day=1))
        target_move = options.get('target_move') or 'posted'
        comparison = options.get('comparison') or 'none'

        if report_type == 'tax_report':
            wizard = self.env['account.tax.report.wizard'].create({
                'period': 'custom',
                'date_from': date_from,
                'date_to': date_to,
                'target_move': target_move,
                'report_kind': 'tax',
            })
            return wizard.with_context(
                active_model='account.tax.report.wizard',
                active_id=wizard.id,
                active_ids=wizard.ids,
            ).check_report()

        if report_type == 'partner_ledger':
            partner_account_type = options.get('partner_account_type') or 'customer_supplier'
            wizard = self.env['account.report.partner.ledger'].create({
                'date_from': date_from,
                'date_to': date_to,
                'target_move': target_move,
                'result_selection': partner_account_type,
                'reconciled': options.get('include_reconciled', True),
                'initial_balance': True,
            })
            return wizard.with_context(
                active_model='account.report.partner.ledger',
                active_id=wizard.id,
                active_ids=wizard.ids,
            ).check_report()

        if report_type == 'general_ledger':
            wizard = self.env['account.report.general.ledger'].create({
                'date_from': date_from,
                'date_to': date_to,
                'target_move': target_move,
                'display_account': 'movement',
                'initial_balance': True,
            })
            return wizard.with_context(
                active_model='account.report.general.ledger',
                active_id=wizard.id,
                active_ids=wizard.ids,
            ).check_report()

        if report_type == 'trial_balance':
            wizard = self.env['account.balance.report'].create({
                'date_from': date_from,
                'date_to': date_to,
                'target_move': target_move,
                'display_account': 'movement',
            })
            return wizard.with_context(
                active_model='account.balance.report',
                active_id=wizard.id,
                active_ids=wizard.ids,
            ).check_report()

        if report_type == 'cash_flow':
            wizard = self.env['account.cash.flow.report'].create({
                'date_from': date_from,
                'date_to': date_to,
                'target_move': target_move,
                'display_detail': 'accounts',
            })
            return wizard.with_context(
                active_model='account.cash.flow.report',
                active_id=wizard.id,
                active_ids=wizard.ids,
            ).check_report()

        if report_type == 'profit_and_loss':
            report_ref = 'accounting_pdf_reports.account_financial_report_profitandloss0'
            comp_date_from, comp_date_to = self._resolve_comparison_range(
                date_from,
                date_to,
                comparison,
                options.get('comparison_date_from'),
                options.get('comparison_date_to'),
            )
            wizard_vals = {
                'account_report_id': self.env.ref(report_ref).id,
                'date_from': date_from,
                'date_to': date_to,
                'target_move': target_move,
                'enable_filter': bool(comp_date_from and comp_date_to),
            }
            if comp_date_from and comp_date_to:
                wizard_vals.update({
                    'filter_cmp': 'filter_date',
                    'label_filter': f'{comp_date_from} - {comp_date_to}',
                    'date_from_cmp': comp_date_from,
                    'date_to_cmp': comp_date_to,
                })
        else:
            report_ref = 'accounting_pdf_reports.account_financial_report_balancesheet0'
            comp_date_to = self._resolve_comparison_date(
                date_to, comparison, options.get('comparison_date_to')
            )
            wizard_vals = {
                'account_report_id': self.env.ref(report_ref).id,
                'date_to': date_to,
                'target_move': target_move,
                'enable_filter': bool(comp_date_to),
            }
            if comp_date_to:
                wizard_vals.update({
                    'filter_cmp': 'filter_date',
                    'label_filter': comp_date_to,
                    'date_to_cmp': comp_date_to,
                })
        wizard = self.env['accounting.report'].create(wizard_vals)
        return wizard.with_context(
            active_model='accounting.report',
            active_id=wizard.id,
            active_ids=wizard.ids,
        ).check_report()
