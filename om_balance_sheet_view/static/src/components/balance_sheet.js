import { Component, onWillStart, useState } from "@odoo/owl";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

function toIsoDate(date) {
    const y = date.getFullYear();
    const m = String(date.getMonth() + 1).padStart(2, "0");
    const d = String(date.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
}

function formatDisplayDate(isoStr) {
    if (!isoStr) {
        return "";
    }
    const [y, m, d] = isoStr.split("-");
    return `${m}/${d}/${y}`;
}

export class OmBalanceSheetView extends Component {
    static template = "om_balance_sheet_view.BalanceSheet";
    static components = { Dropdown, DropdownItem };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");

        const params = this.props.action.params || {};
        const context = this.props.action.context || {};
        const reportType = params.report_type || context.report_type || "balance_sheet";

        const now = new Date();
        const today = toIsoDate(now);
        const yearStart = toIsoDate(new Date(now.getFullYear(), 0, 1));

        this.state = useState({
            loading: true,
            reportType,
            dateFrom: yearStart,
            dateTo: today,
            comparison: "none",
            comparisonDateFrom: "",
            comparisonDateTo: "",
            targetMove: "posted",
            unitScale: "unit", // "unit" | "thousand" | "million"
            partnerAccountType: "customer_supplier",
            includeReconciled: true,
            searchQuery: "",
            expanded: {},
            bannerDismissed: false,
            data: null,
        });

        onWillStart(async () => {
            await this.loadData();
        });
    }

    get isProfitAndLoss() {
        return this.state.reportType === "profit_and_loss";
    }

    get isCashFlow() {
        return this.state.reportType === "cash_flow";
    }

    get isTrialBalance() {
        return this.state.reportType === "trial_balance";
    }

    get isGeneralLedger() {
        return this.state.reportType === "general_ledger";
    }

    get isPartnerLedger() {
        return this.state.reportType === "partner_ledger";
    }

    get isTaxReport() {
        return this.state.reportType === "tax_report";
    }

    get isPeriodReport() {
        return (
            this.isProfitAndLoss ||
            this.isCashFlow ||
            this.isTrialBalance ||
            this.isGeneralLedger ||
            this.isPartnerLedger ||
            this.isTaxReport
        );
    }

    get hasSearch() {
        return this.isTrialBalance || this.isGeneralLedger || this.isPartnerLedger;
    }

    get reportTitle() {
        if (this.isProfitAndLoss) {
            return _t("Profit and Loss");
        }
        if (this.isCashFlow) {
            return _t("Cash Flow Statement");
        }
        if (this.isTrialBalance) {
            return _t("Trial Balance");
        }
        if (this.isGeneralLedger) {
            return _t("General Ledger");
        }
        if (this.isPartnerLedger) {
            return _t("Partner Ledger");
        }
        if (this.isTaxReport) {
            return _t("Tax Return");
        }
        return _t("Balance Sheet");
    }

    get partnerAccountTypeLabel() {
        if (this.state.partnerAccountType === "customer") {
            return _t("Account: Receivable");
        }
        if (this.state.partnerAccountType === "supplier") {
            return _t("Account: Payable");
        }
        return _t("Account: Trade Partners");
    }

    get reportPillLabel() {
        if (this.isCashFlow) {
            return _t("Indirect Cash Flow Statement");
        }
        return this.reportTitle;
    }

    get _options() {
        return {
            report_type: this.state.reportType,
            date_from: this.isPeriodReport ? this.state.dateFrom : false,
            date_to: this.state.dateTo,
            comparison: this.state.comparison,
            comparison_date_from: this.state.comparisonDateFrom || false,
            comparison_date_to: this.state.comparisonDateTo || false,
            target_move: this.state.targetMove,
            partner_account_type: this.state.partnerAccountType,
            include_reconciled: this.state.includeReconciled,
        };
    }

    async loadData() {
        this.state.loading = true;
        try {
            const data = await this.orm.call(
                "om.balance.sheet.report",
                "get_report_data",
                [this._options]
            );
            this.state.data = data;
        } finally {
            this.state.loading = false;
        }
    }

    get formattedDateTo() {
        return formatDisplayDate(this.state.dateTo);
    }

    get formattedDateFrom() {
        return formatDisplayDate(this.state.dateFrom);
    }

    get dateFilterLabel() {
        if (this.isPeriodReport) {
            return `${this.formattedDateFrom} - ${this.formattedDateTo}`;
        }
        return _t("As of %s", this.formattedDateTo);
    }

    get comparisonLabel() {
        if (this.state.comparison === "previous_period") {
            return _t("Previous Period");
        }
        if (this.state.comparison === "same_last_year") {
            return _t("Same Period Last Year");
        }
        if (this.state.comparison === "custom" && this.state.comparisonDateTo) {
            if (this.isPeriodReport && this.state.comparisonDateFrom) {
                return `${formatDisplayDate(this.state.comparisonDateFrom)} - ${formatDisplayDate(this.state.comparisonDateTo)}`;
            }
            return formatDisplayDate(this.state.comparisonDateTo);
        }
        return _t("Comparison");
    }

    get comparisonColumnHeader() {
        if (!this.state.data?.has_comparison) {
            return "";
        }
        if (this.isPeriodReport) {
            return `${formatDisplayDate(this.state.data.comp_date_from)} - ${formatDisplayDate(this.state.data.comp_date_to)}`;
        }
        return _t("As of %s", formatDisplayDate(this.state.data.comp_date_to));
    }

    get targetMoveLabel() {
        return this.state.targetMove === "posted"
            ? _t("Posted Entries, Accrual Basis")
            : _t("All Entries");
    }

    get unitScaleLabel() {
        const sym = this.state.data?.currency?.symbol || "$";
        if (this.state.unitScale === "thousand") {
            return _t("In k%s", sym);
        }
        if (this.state.unitScale === "million") {
            return _t("In M%s", sym);
        }
        return _t("In %s", sym);
    }

    get visibleLines() {
        if (!this.state.data?.lines) {
            return [];
        }
        if (this.isTrialBalance) {
            const q = (this.state.searchQuery || "").trim().toLowerCase();
            if (!q) {
                return this.state.data.lines;
            }
            return this.state.data.lines.filter(
                (line) => line.type === "grand_total" || line.name.toLowerCase().includes(q)
            );
        }
        const q = (this.isGeneralLedger || this.isPartnerLedger)
            ? (this.state.searchQuery || "").trim().toLowerCase()
            : "";
        const rows = [];
        for (const line of this.state.data.lines) {
            if (q && line.type === "category") {
                const accountMatch = line.name.toLowerCase().includes(q);
                const matchingChildren = (line.children || []).filter(
                    (c) =>
                        c.name.toLowerCase().includes(q) ||
                        (c.partner && c.partner.toLowerCase().includes(q))
                );
                if (!accountMatch && !matchingChildren.length) {
                    continue;
                }
            }
            rows.push(line);
            if (line.type === "category" && line.expandable && this.state.expanded[line.id]) {
                for (const child of line.children || []) {
                    rows.push(child);
                }
            }
        }
        return rows;
    }

    toggleExpand(line) {
        if (line.type !== "category" || !line.expandable) {
            return;
        }
        this.state.expanded[line.id] = !this.state.expanded[line.id];
    }

    unfoldAll() {
        if (!this.state.data?.lines) {
            return;
        }
        for (const line of this.state.data.lines) {
            if (line.type === "category" && line.expandable) {
                this.state.expanded[line.id] = true;
            }
        }
    }

    foldAll() {
        this.state.expanded = {};
    }

    async switchReport(reportType) {
        if (this.state.reportType !== reportType) {
            this.state.reportType = reportType;
            this.state.expanded = {};
            this.state.bannerDismissed = false;
            this.state.comparison = "none";
            this.state.searchQuery = "";
            this.state.data = null;
            await this.loadData();
        }
    }

    async setDatePreset(preset) {
        const now = new Date();
        let fromDate = null;
        let toDate = null;

        if (preset === "today") {
            toDate = now;
        } else if (preset === "this_month") {
            fromDate = new Date(now.getFullYear(), now.getMonth(), 1);
            toDate = new Date(now.getFullYear(), now.getMonth() + 1, 0);
        } else if (preset === "this_quarter") {
            const q = Math.floor(now.getMonth() / 3);
            fromDate = new Date(now.getFullYear(), q * 3, 1);
            toDate = new Date(now.getFullYear(), q * 3 + 3, 0);
        } else if (preset === "this_year") {
            fromDate = new Date(now.getFullYear(), 0, 1);
            toDate = new Date(now.getFullYear(), 11, 31);
        } else if (preset === "last_month") {
            fromDate = new Date(now.getFullYear(), now.getMonth() - 1, 1);
            toDate = new Date(now.getFullYear(), now.getMonth(), 0);
        } else if (preset === "last_quarter") {
            const q = Math.floor(now.getMonth() / 3);
            fromDate = new Date(now.getFullYear(), (q - 1) * 3, 1);
            toDate = new Date(now.getFullYear(), q * 3, 0);
        } else if (preset === "last_year") {
            fromDate = new Date(now.getFullYear() - 1, 0, 1);
            toDate = new Date(now.getFullYear() - 1, 11, 31);
        }

        if (toDate) {
            if (fromDate && this.isPeriodReport) {
                this.state.dateFrom = toIsoDate(fromDate);
            }
            this.state.dateTo = toIsoDate(toDate);
            this.state.bannerDismissed = false;
            await this.loadData();
        }
    }

    async onCustomDateFromChange(ev) {
        const val = ev.target.value;
        if (val) {
            this.state.dateFrom = val;
            this.state.bannerDismissed = false;
            await this.loadData();
        }
    }

    async onCustomDateChange(ev) {
        const val = ev.target.value;
        if (val) {
            this.state.dateTo = val;
            this.state.bannerDismissed = false;
            await this.loadData();
        }
    }

    async setComparison(mode) {
        this.state.comparison = mode;
        if (mode !== "custom") {
            await this.loadData();
        }
    }

    async onComparisonDateFromChange(ev) {
        const val = ev.target.value;
        if (val) {
            this.state.comparison = "custom";
            this.state.comparisonDateFrom = val;
            if (this.state.comparisonDateTo) {
                await this.loadData();
            }
        }
    }

    async onComparisonDateChange(ev) {
        const val = ev.target.value;
        if (val) {
            this.state.comparison = "custom";
            this.state.comparisonDateTo = val;
            if (!this.isPeriodReport || this.state.comparisonDateFrom) {
                await this.loadData();
            }
        }
    }

    async setTargetMove(mode) {
        if (this.state.targetMove !== mode) {
            this.state.targetMove = mode;
            await this.loadData();
        }
    }

    async setPartnerAccountType(accountType) {
        if (this.state.partnerAccountType !== accountType) {
            this.state.partnerAccountType = accountType;
            await this.loadData();
        }
    }

    async toggleIncludeReconciled() {
        this.state.includeReconciled = !this.state.includeReconciled;
        await this.loadData();
    }

    setUnitScale(scale) {
        this.state.unitScale = scale;
    }

    dismissBanner() {
        this.state.bannerDismissed = true;
    }

    formatAmount(amount) {
        if (amount === null || amount === undefined) {
            return "";
        }
        let val = amount;
        if (this.state.unitScale === "thousand") {
            val = val / 1000.0;
        } else if (this.state.unitScale === "million") {
            val = val / 1000000.0;
        }
        const decimals = this.state.data?.currency?.decimal_places ?? 2;
        if (Math.abs(val) < Math.pow(10, -(decimals + 1))) {
            val = 0;
        }
        return val.toLocaleString(undefined, {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals,
        });
    }

    isNegative(amount) {
        const decimals = this.state.data?.currency?.decimal_places ?? 2;
        return amount !== null && amount !== undefined && amount < -Math.pow(10, -(decimals + 1));
    }

    isZero(amount) {
        const decimals = this.state.data?.currency?.decimal_places ?? 2;
        return amount !== null && amount !== undefined && Math.abs(amount) < Math.pow(10, -(decimals + 1));
    }

    async openJournalItems(line) {
        if (!line.account_id) {
            return;
        }
        const action = await this.orm.call(
            "om.balance.sheet.report",
            "action_open_journal_items",
            [line.account_id, this._options]
        );
        if (action) {
            await this.actionService.doAction(action);
        }
    }

    async openJournalEntry(line) {
        if (!line.move_id) {
            return;
        }
        const action = await this.orm.call(
            "om.balance.sheet.report",
            "action_open_journal_entry",
            [line.move_id]
        );
        if (action) {
            await this.actionService.doAction(action);
        }
    }

    async openPartnerItems(line) {
        if (!line.partner_id) {
            return;
        }
        const action = await this.orm.call(
            "om.balance.sheet.report",
            "action_open_partner_items",
            [line.partner_id, this._options]
        );
        if (action) {
            await this.actionService.doAction(action);
        }
    }

    async openTaxItems(line) {
        if (!line.tax_id) {
            return;
        }
        const action = await this.orm.call(
            "om.balance.sheet.report",
            "action_open_tax_items",
            [line.tax_id, this._options]
        );
        if (action) {
            await this.actionService.doAction(action);
        }
    }

    async onCloseTaxPeriod() {
        const action = await this.orm.call(
            "om.balance.sheet.report",
            "action_close_tax_period",
            [this._options]
        );
        if (action) {
            await this.actionService.doAction(action);
        }
    }

    async onPrintPdf() {
        const action = await this.orm.call(
            "om.balance.sheet.report",
            "action_print_pdf",
            [this._options]
        );
        if (action) {
            await this.actionService.doAction(action);
        }
    }

    async onOpenClassicWizard() {
        let actionXmlId = "accounting_pdf_reports.action_account_report_bs";
        if (this.isProfitAndLoss) {
            actionXmlId = "accounting_pdf_reports.action_account_report_pl";
        } else if (this.isCashFlow) {
            actionXmlId = "accounting_pdf_reports.action_account_cash_flow_report";
        } else if (this.isTrialBalance) {
            actionXmlId = "accounting_pdf_reports.action_account_balance_menu";
        } else if (this.isGeneralLedger) {
            actionXmlId = "accounting_pdf_reports.action_account_general_ledger_menu";
        } else if (this.isPartnerLedger) {
            actionXmlId = "accounting_pdf_reports.action_account_partner_ledger_menu";
        } else if (this.isTaxReport) {
            actionXmlId = "accounting_pdf_reports.action_account_tax_report";
        }
        await this.actionService.doAction(actionXmlId);
    }
}

registry.category("actions").add("om_balance_sheet_view", OmBalanceSheetView);
