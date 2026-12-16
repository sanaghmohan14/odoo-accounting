from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install')
class TestBalanceSheetView(AccountTestInvoicingCommon):

    def _create_move(self, date, debit_account, credit_account, amount, post=True):
        move = self.env['account.move'].create({
            'journal_id': self.company_data['default_journal_misc'].id,
            'date': date,
            'line_ids': [
                (0, 0, {'name': 'debit', 'balance': amount, 'account_id': debit_account.id}),
                (0, 0, {'name': 'credit', 'balance': -amount, 'account_id': credit_account.id}),
            ],
        })
        if post:
            move.action_post()
        return move

    def _find_line(self, lines, line_id):
        for line in lines:
            if line['id'] == line_id:
                return line
        raise AssertionError(f"Line {line_id!r} not found")

    def test_menu_points_to_enterprise_client_action(self):
        menu = self.env.ref('accounting_pdf_reports.menu_account_report_bs')
        expected_action = self.env.ref('om_balance_sheet_view.action_om_balance_sheet_view')
        self.assertEqual(menu.action, expected_action)
        self.assertEqual(expected_action.tag, 'om_balance_sheet_view')

    def test_balance_sheet_structure_and_balancing(self):
        self.init_invoice('out_invoice', amounts=[1000.0], invoice_date='2026-06-01', taxes=[], post=True)
        self.init_invoice('in_invoice', amounts=[400.0], invoice_date='2026-06-15', taxes=[], post=True)

        data = self.env['om.balance.sheet.report'].get_balance_sheet_data({
            'date_to': '2026-12-31',
            'target_move': 'posted',
            'comparison': 'none',
        })
        lines = data['lines']
        total_assets = self._find_line(lines, 'total_assets')['balance']
        total_liab_eq = self._find_line(lines, 'total_liab_equity')['balance']
        self.assertAlmostEqual(total_assets, total_liab_eq)
        self.assertAlmostEqual(self._find_line(lines, 'accounts_receivable')['balance'], 1000.0)
        self.assertAlmostEqual(self._find_line(lines, 'accounts_payable')['balance'], 400.0)
        self.assertAlmostEqual(self._find_line(lines, 'unallocated_earnings')['balance'], 600.0)

        ar_line = self._find_line(lines, 'accounts_receivable')
        self.assertTrue(ar_line['expandable'])
        self.assertTrue(ar_line['children'])

    def test_unposted_warning_and_target_move_filter(self):
        cash = self.company_data['default_account_assets']
        equity = self.env['account.account'].create({
            'code': 'EQTEST', 'name': 'Test Equity', 'account_type': 'equity',
        })
        self._create_move('2026-05-01', cash, equity, 500.0, post=False)

        report = self.env['om.balance.sheet.report']
        posted_data = report.get_balance_sheet_data({
            'date_to': '2026-12-31',
            'target_move': 'posted',
        })
        self.assertTrue(posted_data['unposted_warning'])
        self.assertAlmostEqual(self._find_line(posted_data['lines'], 'retained_earnings')['balance'], 0.0)

        all_data = report.get_balance_sheet_data({
            'date_to': '2026-12-31',
            'target_move': 'all',
        })
        self.assertAlmostEqual(self._find_line(all_data['lines'], 'retained_earnings')['balance'], 500.0)

    def test_comparison_and_drilldown_and_print(self):
        self.init_invoice('out_invoice', amounts=[250.0], invoice_date='2025-03-01', taxes=[], post=True)
        self.init_invoice('out_invoice', amounts=[750.0], invoice_date='2026-03-01', taxes=[], post=True)

        report = self.env['om.balance.sheet.report']
        data = report.get_balance_sheet_data({
            'date_to': '2026-12-31',
            'comparison': 'same_last_year',
            'target_move': 'posted',
        })
        self.assertTrue(data['has_comparison'])
        self.assertEqual(data['comp_date_to'], '2025-12-31')
        ar = self._find_line(data['lines'], 'accounts_receivable')
        self.assertAlmostEqual(ar['balance'], 1000.0)
        self.assertAlmostEqual(ar['comp_balance'], 250.0)

        ar_account_id = ar['children'][0]['account_id']
        aml_action = report.action_open_journal_items(ar_account_id, {'date_to': '2026-12-31'})
        self.assertEqual(aml_action['res_model'], 'account.move.line')
        self.assertEqual(aml_action['views'], [[False, 'list'], [False, 'form']])

        pdf_action = report.action_print_pdf({'date_to': '2026-12-31', 'target_move': 'posted'})
        self.assertEqual(pdf_action['type'], 'ir.actions.report')

    def test_profit_and_loss_menu_and_computation(self):
        menu = self.env.ref('accounting_pdf_reports.menu_account_report_pl')
        expected_action = self.env.ref('om_balance_sheet_view.action_om_profit_and_loss_view')
        self.assertEqual(menu.action, expected_action)
        self.assertEqual(expected_action.tag, 'om_balance_sheet_view')

        # 2025 revenue should be excluded from 2026 P&L
        self.init_invoice('out_invoice', amounts=[500.0], invoice_date='2025-11-01', taxes=[], post=True)
        # 2026 revenue and expenses
        self.init_invoice('out_invoice', amounts=[1200.0], invoice_date='2026-06-01', taxes=[], post=True)
        self.init_invoice('in_invoice', amounts=[300.0], invoice_date='2026-06-15', taxes=[], post=True)

        report = self.env['om.balance.sheet.report']
        data = report.get_report_data({
            'report_type': 'profit_and_loss',
            'date_from': '2026-01-01',
            'date_to': '2026-12-31',
            'comparison': 'same_last_year',
            'target_move': 'posted',
        })
        lines = data['lines']
        self.assertAlmostEqual(self._find_line(lines, 'revenue')['balance'], 1200.0)
        self.assertAlmostEqual(self._find_line(lines, 'expense')['balance'], 300.0)
        self.assertAlmostEqual(self._find_line(lines, 'gross_profit')['balance'], 1200.0)
        self.assertAlmostEqual(self._find_line(lines, 'net_operating_income')['balance'], 900.0)
        self.assertAlmostEqual(self._find_line(lines, 'net_income')['balance'], 900.0)

        # Comparison against 2025
        self.assertTrue(data['has_comparison'])
        self.assertEqual(data['comp_date_from'], '2025-01-01')
        self.assertEqual(data['comp_date_to'], '2025-12-31')
        self.assertAlmostEqual(self._find_line(lines, 'revenue')['comp_balance'], 500.0)
        self.assertAlmostEqual(self._find_line(lines, 'net_income')['comp_balance'], 500.0)

        # Drill-down & Print PDF for P&L
        rev_account_id = self._find_line(lines, 'revenue')['children'][0]['account_id']
        aml_action = report.action_open_journal_items(rev_account_id, {
            'report_type': 'profit_and_loss',
            'date_from': '2026-01-01',
            'date_to': '2026-12-31',
        })
        self.assertIn(('date', '>=', '2026-01-01'), aml_action['domain'])

        pdf_action = report.action_print_pdf({
            'report_type': 'profit_and_loss',
            'date_from': '2026-01-01',
            'date_to': '2026-12-31',
            'target_move': 'posted',
        })
        self.assertEqual(pdf_action['type'], 'ir.actions.report')

    def test_cash_flow_statement_menu_and_reconciliation(self):
        menu = self.env.ref('accounting_pdf_reports.menu_account_report_cash_flow')
        expected_action = self.env.ref('om_balance_sheet_view.action_om_cash_flow_view')
        self.assertEqual(menu.action, expected_action)
        self.assertEqual(expected_action.tag, 'om_balance_sheet_view')

        cash_acc = self.env['account.account'].create({
            'code': 'CASHCF', 'name': 'Cash CF', 'account_type': 'asset_cash',
        })
        equity_acc = self.env['account.account'].create({
            'code': 'EQCF', 'name': 'Equity CF', 'account_type': 'equity',
        })
        income_acc = self.company_data['default_account_revenue']
        ar_acc = self.company_data['default_account_receivable']

        # Opening cash before period: 2000
        self._create_move('2026-01-15', cash_acc, equity_acc, 2000.0, post=True)
        # In period: credit sale of 1000 (increases AR -> operating outflow -1000, net profit +1000 -> 0 cash)
        self._create_move('2026-06-10', ar_acc, income_acc, 1000.0, post=True)
        # In period: customer pays 600 into cash (decreases AR -> +600 cash inflow)
        self._create_move('2026-06-20', cash_acc, ar_acc, 600.0, post=True)

        report = self.env['om.balance.sheet.report']
        data = report.get_report_data({
            'report_type': 'cash_flow',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
        })
        lines = data['lines']
        self.assertAlmostEqual(self._find_line(lines, 'cf_net_profit')['balance'], 1000.0)
        self.assertAlmostEqual(self._find_line(lines, 'cf_trade_receivables')['balance'], -400.0)
        self.assertAlmostEqual(self._find_line(lines, 'cf_total_operating')['balance'], 600.0)
        self.assertAlmostEqual(self._find_line(lines, 'cf_not_reconciled')['balance'], 0.0)
        self.assertAlmostEqual(self._find_line(lines, 'cf_cash_beginning')['balance'], 2000.0)
        self.assertAlmostEqual(self._find_line(lines, 'cf_variation')['balance'], 600.0)
        self.assertAlmostEqual(self._find_line(lines, 'cf_cash_end')['balance'], 2600.0)

        pdf_action = report.action_print_pdf({
            'report_type': 'cash_flow',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
        })
        self.assertEqual(pdf_action['type'], 'ir.actions.report')

    def test_trial_balance_menu_and_columns(self):
        menu = self.env.ref('accounting_pdf_reports.menu_general_balance_report')
        expected_action = self.env.ref('om_balance_sheet_view.action_om_trial_balance_view')
        self.assertEqual(menu.action, expected_action)
        self.assertEqual(expected_action.tag, 'om_balance_sheet_view')

        cash_acc = self.env['account.account'].create({
            'code': 'CASHTB', 'name': 'Cash TB', 'account_type': 'asset_cash',
        })
        equity_acc = self.env['account.account'].create({
            'code': 'EQTB', 'name': 'Equity TB', 'account_type': 'equity',
        })
        income_acc = self.company_data['default_account_revenue']
        ar_acc = self.company_data['default_account_receivable']

        # Initial balance before period: 1000
        self._create_move('2026-01-10', cash_acc, equity_acc, 1000.0, post=True)
        # Period movement: 500 invoice
        self._create_move('2026-06-10', ar_acc, income_acc, 500.0, post=True)

        report = self.env['om.balance.sheet.report']
        data = report.get_report_data({
            'report_type': 'trial_balance',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
        })
        lines = data['lines']
        cash_line = self._find_line(lines, f'tb_acc_{cash_acc.id}')
        self.assertAlmostEqual(cash_line['init_balance'], 1000.0)
        self.assertAlmostEqual(cash_line['debit'], 0.0)
        self.assertAlmostEqual(cash_line['credit'], 0.0)
        self.assertAlmostEqual(cash_line['end_balance'], 1000.0)

        ar_line = self._find_line(lines, f'tb_acc_{ar_acc.id}')
        self.assertAlmostEqual(ar_line['debit'], 500.0)
        self.assertAlmostEqual(ar_line['end_balance'], 500.0)

        total_line = self._find_line(lines, 'tb_total')
        self.assertAlmostEqual(total_line['init_balance'], 0.0)
        self.assertAlmostEqual(total_line['debit'], 500.0)
        self.assertAlmostEqual(total_line['credit'], 500.0)
        self.assertAlmostEqual(total_line['end_balance'], 0.0)

        pdf_action = report.action_print_pdf({
            'report_type': 'trial_balance',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
        })
        self.assertEqual(pdf_action['type'], 'ir.actions.report')

    def test_general_ledger_menu_and_lines(self):
        menu = self.env.ref('accounting_pdf_reports.menu_general_ledger')
        expected_action = self.env.ref('om_balance_sheet_view.action_om_general_ledger_view')
        self.assertEqual(menu.action, expected_action)
        self.assertEqual(expected_action.tag, 'om_balance_sheet_view')

        cash_acc = self.env['account.account'].create({
            'code': 'CASHGL', 'name': 'Cash GL', 'account_type': 'asset_cash',
        })
        equity_acc = self.env['account.account'].create({
            'code': 'EQGL', 'name': 'Equity GL', 'account_type': 'equity',
        })
        income_acc = self.company_data['default_account_revenue']

        # Initial balance before period: 1000
        self._create_move('2026-01-10', cash_acc, equity_acc, 1000.0, post=True)
        # Period move: 300 cash sale
        move = self._create_move('2026-06-15', cash_acc, income_acc, 300.0, post=True)

        report = self.env['om.balance.sheet.report']
        data = report.get_report_data({
            'report_type': 'general_ledger',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
        })
        lines = data['lines']
        cash_line = self._find_line(lines, f'gl_acc_{cash_acc.id}')
        self.assertTrue(cash_line['expandable'])
        self.assertAlmostEqual(cash_line['debit'], 300.0)
        self.assertAlmostEqual(cash_line['credit'], 0.0)
        self.assertAlmostEqual(cash_line['balance'], 1300.0)
        self.assertEqual(len(cash_line['children']), 2)  # Initial Balance + period move line

        total_line = self._find_line(lines, 'gl_total')
        self.assertAlmostEqual(total_line['debit'], 300.0)
        self.assertAlmostEqual(total_line['credit'], 300.0)
        self.assertAlmostEqual(total_line['balance'], 0.0)

        move_action = report.action_open_journal_entry(move.id)
        self.assertEqual(move_action['res_model'], 'account.move')
        self.assertEqual(move_action['res_id'], move.id)

        pdf_action = report.action_print_pdf({
            'report_type': 'general_ledger',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
        })
        self.assertEqual(pdf_action['type'], 'ir.actions.report')

    def test_partner_ledger_menu_and_lines(self):
        menu = self.env.ref('accounting_pdf_reports.menu_partner_ledger')
        expected_action = self.env.ref('om_balance_sheet_view.action_om_partner_ledger_view')
        self.assertEqual(menu.action, expected_action)
        self.assertEqual(expected_action.tag, 'om_balance_sheet_view')

        # Prior period invoice: 200
        self.init_invoice('out_invoice', amounts=[200.0], invoice_date='2026-01-15', taxes=[], post=True)
        # Current period invoice: 800
        self.init_invoice('out_invoice', amounts=[800.0], invoice_date='2026-06-10', taxes=[], post=True)

        partner = self.partner_a
        report = self.env['om.balance.sheet.report']
        data = report.get_report_data({
            'report_type': 'partner_ledger',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
            'partner_account_type': 'customer_supplier',
        })
        lines = data['lines']
        p_line = self._find_line(lines, f'pl_partner_{partner.id}')
        self.assertTrue(p_line['expandable'])
        self.assertAlmostEqual(p_line['debit'], 800.0)
        self.assertAlmostEqual(p_line['credit'], 0.0)
        self.assertAlmostEqual(p_line['balance'], 1000.0)
        self.assertEqual(len(p_line['children']), 2)  # Initial Balance + June invoice

        total_line = self._find_line(lines, 'pl_total')
        self.assertAlmostEqual(total_line['debit'], 800.0)
        self.assertAlmostEqual(total_line['balance'], 1000.0)

        p_action = report.action_open_partner_items(partner.id, {
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'partner_account_type': 'customer_supplier',
        })
        self.assertEqual(p_action['res_model'], 'account.move.line')

        pdf_action = report.action_print_pdf({
            'report_type': 'partner_ledger',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
        })
        self.assertEqual(pdf_action['type'], 'ir.actions.report')

    def test_tax_report_menu_and_sections(self):
        menu = self.env.ref('accounting_pdf_reports.menu_account_report')
        expected_action = self.env.ref('om_balance_sheet_view.action_om_tax_report_view')
        self.assertEqual(menu.action, expected_action)
        self.assertEqual(expected_action.tag, 'om_balance_sheet_view')

        # Create a sale invoice with default sale tax and a purchase bill with default purchase tax
        self.init_invoice('out_invoice', amounts=[1000.0], invoice_date='2026-06-10', post=True)
        self.init_invoice('in_invoice', amounts=[400.0], invoice_date='2026-06-12', post=True)

        report = self.env['om.balance.sheet.report']
        data = report.get_report_data({
            'report_type': 'tax_report',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
        })
        lines = data['lines']
        sales_sec = self._find_line(lines, 'sec_sales')
        purchases_sec = self._find_line(lines, 'sec_purchases')
        net_line = self._find_line(lines, 'tax_net_payable')
        self.assertAlmostEqual(sales_sec['taxable'], 1000.0)
        self.assertAlmostEqual(purchases_sec['taxable'], 400.0)
        self.assertAlmostEqual(net_line['tax'], sales_sec['tax'] - purchases_sec['tax'])

        pdf_action = report.action_print_pdf({
            'report_type': 'tax_report',
            'date_from': '2026-06-01',
            'date_to': '2026-06-30',
            'target_move': 'posted',
        })
        self.assertEqual(pdf_action['type'], 'ir.actions.report')
