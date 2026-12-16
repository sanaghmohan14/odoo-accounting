{
    'name': 'Balance Sheet Enterprise View',
    'version': '19.0.1.0.0',
    'category': 'Accounting',
    'summary': 'Interactive Enterprise-style Balance Sheet view for Odoo 19 Community',
    'description': 'Replaces the Balance Sheet wizard with an interactive Enterprise-style '
                   'Balance Sheet report view featuring expandable account groups, '
                   'date & comparison filters, unposted entries notice, drill-down to '
                   'journal items, and direct PDF printing.',
    'author': 'Custom',
    'license': 'LGPL-3',
    'depends': [
        'accounting_pdf_reports',
        'account',
        'web',
    ],
    'data': [
        'views/balance_sheet_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'om_balance_sheet_view/static/src/components/balance_sheet.js',
            'om_balance_sheet_view/static/src/components/balance_sheet.xml',
            'om_balance_sheet_view/static/src/components/balance_sheet.scss',
        ],
    },
    'installable': True,
    'application': False,
}
