/** AV Quote Builder: Quote -> Rooms -> Lines on one screen (Portal.io / D-Tools style).
 *  Everything happens here: add a room, add a product (or create it, or its supplier, in a
 *  modal), pick/switch supplier, edit sell/discount, options, accessories, drag to reorder,
 *  view by room or by category, factor pricing, and dictation ("Add 2 SM58 to the stage"). */
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { Component, onWillStart, onWillUnmount, onMounted, useState, useRef } from "@odoo/owl";

const GROUP_ORDER = ["audio", "video", "network", "lighting", "other", "labor"];

export class AvQuoteBuilder extends Component {
    static template = "av_products.QuoteBuilder";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialogSvc = useService("dialog");
        this.notification = useService("notification");
        const params = this.props.action.params || {};
        const ctx = this.props.action.context || {};
        this.orderId = params.order_id || ctx.active_id || false;
        this.state = useState({
            data: null,
            otherActions: false,
            loading: true,
            view: "room",
            showCost: true,
            activeRoomId: false,
            activeSystemId: false,
            selected: {}, // v1.9 multi-select: lineId -> true
            newSystem: "",
            search: null, // {key, target:{mode, roomId, lineId}, q, results, hi, busy}
            recs: {}, // lineId -> [cards]
            modal: null,
            descView: null, // v1.10 description-only window {title, text}
            sideOpen: false, // v1.10 mobile: totals bar expanded
            cmdText: "",
            cmdPreview: false,
            listening: false,
            renaming: false,
            newRoom: "",
            dropTarget: null,
            collapsed: {},
            start: { q: "", results: [], title: "", partnerId: false, partnerName: "" },
            lists: { brand: [], type: [], vendor: [] },
            fdraft: {}, // factor inputs being typed: key -> text (keeps the caret steady while totals update live)
            quickLabor: null, // {lineId|roomId, hours, description, rate}
        });
        this.factorTimers = {};
        this.cmdRef = useRef("cmd");
        this.drag = null;
        this.searchTimer = null;
        this.pollTimer = setInterval(() => this.poll(), 5000);
        onWillUnmount(() => {
            clearInterval(this.pollTimer);
            if (this.recognition) {
                try { this.recognition.stop(); } catch { /* ignore */ }
            }
        });
        onWillStart(async () => {
            if (this.orderId) {
                await this.load();
            } else {
                this.state.loading = false;
            }
        });
        onMounted(() => {
            this.speechSupported = !!(window.SpeechRecognition || window.webkitSpeechRecognition);
        });
    }

    // ------------------------------------------------------------------ data
    async load() {
        const data = await this.orm.call("sale.order", "av_builder_data", [[this.orderId]]);
        if (data.pdf && data.pdf.grouping) {
            this.state.view = data.pdf.grouping;
        }
        this.setData(data);
        if (this.state.view === "system" && data.editable && !data.systems.length) {
            await this.call("ensure_systems", {}, { silent: true });
        }
        this.state.loading = false;
    }

    async setView(view) {
        this.state.view = view;
        this.state.selected = {};
        if (!this.state.data) {
            return;
        }
        if (view === "system" && this.state.data.editable && this.state.data.system_presets.length) {
            await this.call("ensure_systems", {}, { silent: true });  // Audio / Video / Network / Control / Lighting
        }
        this.call("set_pdf", { grouping: view }, { silent: true });  // the customer PDF follows the builder view
    }

    setData(data) {
        this.state.data = data;
        const roomIds = data.rooms.map((r) => r.id);
        if (!roomIds.includes(this.state.activeRoomId)) {
            this.state.activeRoomId = roomIds.length ? roomIds[roomIds.length - 1] : false;
        }
        const sysIds = (data.systems || []).map((s) => s.id);
        if (!sysIds.includes(this.state.activeSystemId)) {
            this.state.activeSystemId = sysIds.length ? sysIds[0] : false;
        }
        const ids = new Set(data.lines.map((l) => l.id));
        for (const k of Object.keys(this.state.selected)) {
            if (!ids.has(parseInt(k))) {
                delete this.state.selected[k];
            }
        }
    }

    async call(op, payload = {}, { silent = false } = {}) {
        try {
            const data = await this.orm.call("sale.order", "av_builder_call", [[this.orderId], op, payload]);
            this.setData(data);
            return data.result;
        } catch (e) {
            if (!silent) {
                throw e;
            }
        }
    }

    async poll() {
        const d = this.state.data;
        if (!d || !d.commands.some((c) => c.state === "queued")) {
            return;
        }
        await this.call("refresh", {}, { silent: true });
    }

    // ------------------------------------------------------------------ format helpers
    money(v) {
        const c = this.state.data?.currency || { symbol: "$", position: "before", digits: 2 };
        const n = (v || 0).toLocaleString(undefined, {
            minimumFractionDigits: c.digits,
            maximumFractionDigits: c.digits,
        });
        return c.position === "after" ? `${n} ${c.symbol}` : `${c.symbol}${n}`;
    }
    num(v, digits = 2) {
        return (v || 0).toFixed(digits);
    }
    qty(v) {
        return Number.isInteger(v) ? String(v) : String(Math.round(v * 100) / 100);
    }
    pct(v) {
        return `${Math.round((v || 0) * 10) / 10}%`;
    }

    get rooms() {
        return this.state.data ? this.state.data.rooms : [];
    }
    linesOf(roomId) {
        return this.state.data.lines.filter((l) => l.room_id === roomId && !l.parent_id);
    }
    childrenOf(lineId) {
        return this.state.data.lines.filter((l) => l.parent_id === lineId);
    }
    get groups() {
        const d = this.state.data;
        return GROUP_ORDER.map((k) => d.groups.find((g) => g.key === k)).filter(Boolean);
    }
    linesOfGroup(key) {
        const lines = this.state.data.lines;
        const isLabor = (l) => l.kind === "labor" || l.kind === "labor_manual";
        return key === "labor"
            ? lines.filter(isLabor)
            : lines.filter((l) => l.group === key && !isLabor(l));
    }
    roomName(roomId) {
        const r = this.rooms.find((x) => x.id === roomId);
        return r ? r.name : "";
    }

    // ------------------------------------------------------------------ v1.9 systems / unassigned / multi-select
    get systems() {
        return this.state.data ? (this.state.data.systems || []) : [];
    }
    systemName(systemId) {
        const s = this.systems.find((x) => x.id === systemId);
        return s ? s.name : "";
    }
    linesOfSystem(systemId) {
        return this.state.data.lines
            .filter((l) => (l.system_id || false) === systemId && !l.parent_id)
            .sort((a, b) => (a.sys_sort - b.sys_sort) || (a.id - b.id));
    }
    get unassignedLines() {
        return this.state.data ? this.linesOf(false) : [];
    }
    get selectedIds() {
        return Object.keys(this.state.selected).filter((k) => this.state.selected[k]).map((k) => parseInt(k));
    }
    isSelected(line) {
        return !!this.state.selected[line.id];
    }
    toggleSelect(line, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        if (this.state.selected[line.id]) {
            delete this.state.selected[line.id];
        } else {
            this.state.selected[line.id] = true;
        }
    }
    selectAllIn(lines, on) {
        for (const l of lines) {
            if (on) {
                this.state.selected[l.id] = true;
            } else {
                delete this.state.selected[l.id];
            }
        }
    }
    allSelected(lines) {
        return lines.length > 0 && lines.every((l) => this.state.selected[l.id]);
    }
    clearSelection() {
        this.state.selected = {};
    }
    async assign(ids, payload) {
        if (!ids.length) {
            return;
        }
        const res = await this.call("assign", { line_ids: ids, ...payload });
        this.state.selected = {};
        if (res && res.count) {
            ids.forEach((id) => this.flash(id));
        }
        return res;
    }
    /** Quick picker (select on a line, or the bulk bar): "" = Unassigned, "new" = type a name. */
    async pickRoom(ids, value, ev = null) {
        if (value === "new") {
            const name = (window.prompt(_t("New room name")) || "").trim();
            if (name) {
                await this.assign(ids, { room_name: name });
            } else if (ev) {
                ev.target.value = ev.target.dataset.current || "";
            }
            return;
        }
        const id = parseInt(value) || 0;
        await this.assign(ids, id ? { room_id: id } : { unassign_room: true });
    }
    async pickSystem(ids, value, ev = null) {
        if (value === "new") {
            const name = (window.prompt(_t("New system name (e.g. Security, Broadcast)")) || "").trim();
            if (name) {
                await this.assign(ids, { system_name: name });
            } else if (ev) {
                ev.target.value = ev.target.dataset.current || "";
            }
            return;
        }
        if (String(value).startsWith("p:")) {
            await this.assign(ids, { system_name: value.slice(2) });  // a preset not on this quote yet
            return;
        }
        const id = parseInt(value) || 0;
        await this.assign(ids, id ? { system_id: id } : { no_system: true });
    }
    lineIdsFor(line) {
        // a selected line carries the whole selection with it
        return this.state.selected[line.id] && this.selectedIds.length > 1 ? this.selectedIds : [line.id];
    }
    async addSystem(name) {
        name = (name || this.state.newSystem || "").trim();
        if (!name) {
            return;
        }
        const res = await this.call("add_system", { name });
        this.state.newSystem = "";
        this.state.activeSystemId = res.system_id;
    }
    onNewSystemKey(ev) {
        if (ev.key === "Enter") {
            this.addSystem();
        }
    }
    async renameSystem(system, ev) {
        const name = ev.target.value.trim();
        this.state.renaming = false;
        if (name && name !== system.name) {
            await this.call("rename_system", { system_id: system.id, name });
        }
    }
    async deleteSystem(system) {
        if (system.count && !window.confirm(_t("Remove the \"%s\" heading? Its %s line(s) stay on the quote (no system).", system.name, system.count))) {
            return;
        }
        await this.call("delete_system", { system_id: system.id });
    }
    get latestCommands() {
        return (this.state.data?.commands || []).filter((c) => !["dismissed"].includes(c.state)).slice(0, 2);
    }

    // ------------------------------------------------------------------ start screen
    async startSearch(ev) {
        this.state.start.q = ev.target.value;
        this.state.start.partnerId = false;
        this.state.start.results = this.state.start.q
            ? await this.orm.call("sale.order", "av_builder_lookup", ["customer", this.state.start.q, 8])
            : [];
    }
    pickStartCustomer(p) {
        this.state.start.partnerId = p.id;
        this.state.start.q = p.name;
        this.state.start.results = [];
    }
    async createQuote() {
        const s = this.state.start;
        if (!s.partnerId && !s.q.trim()) {
            this.notification.add(_t("Pick or type a customer first."), { type: "warning" });
            return;
        }
        const id = await this.orm.call("sale.order", "av_builder_new", [], {
            partner_id: s.partnerId || false,
            partner_name: s.partnerId ? false : s.q.trim(),
            title: s.title || false,
        });
        this.orderId = id;
        await this.load();
        this.action.doAction(
            { type: "ir.actions.client", tag: "av_quote_builder", name: _t("Quote Builder"),
              params: { order_id: id }, context: { active_id: id } },
            { stackPosition: "replaceCurrentAction" }
        );
    }

    // ------------------------------------------------------------------ rooms
    async addRoom(name) {
        name = (name || this.state.newRoom || "").trim();
        if (!name) {
            return;
        }
        const res = await this.call("add_room", { name });
        this.state.newRoom = "";
        this.state.activeRoomId = res.room_id;
        this.openSearch({ mode: "room", roomId: res.room_id });
    }
    onNewRoomKey(ev) {
        if (ev.key === "Enter") {
            this.addRoom();
        }
    }
    startRename(room) {
        this.state.renaming = room.id;
    }
    async renameRoom(room, ev) {
        const name = ev.target.value.trim();
        this.state.renaming = false;
        if (name && name !== room.name) {
            await this.call("rename_room", { room_id: room.id, name });
        }
    }
    onRenameKey(room, ev) {
        if (ev.key === "Enter") {
            ev.target.blur();
        } else if (ev.key === "Escape") {
            this.state.renaming = false;
        }
    }
    async deleteRoom(room) {
        if (room.count && !window.confirm(_t("Delete room \"%s\" and its %s line(s)?", room.name, room.count))) {
            return;
        }
        await this.call("delete_room", { room_id: room.id });
    }
    async duplicateRoom(room) {
        await this.call("duplicate_room", { room_id: room.id });
    }
    toggleRoom(room) {
        this.state.collapsed[room.id] = !this.state.collapsed[room.id];
    }

    // ------------------------------------------------------------------ product search / add
    searchKey(target) {
        return `${target.mode}-${target.roomId || ""}-${target.lineId || ""}-${target.systemId || ""}`;
    }
    isSearch(mode, id) {
        const s = this.state.search;
        if (!s) {
            return false;
        }
        if (mode === "system") {
            return s.target.mode === mode && s.target.systemId === id;
        }
        return s.target.mode === mode && (mode === "room" ? s.target.roomId === id : s.target.lineId === id);
    }
    openSearch(target) {
        if (this.state.search && this.searchKey(this.state.search.target) === this.searchKey(target)) {
            return;
        }
        this.state.search = { target, q: "", results: [], hi: 0, busy: false, qty: 1 };
        if (target.roomId) {
            this.state.activeRoomId = target.roomId;
        }
        if (target.systemId) {
            this.state.activeSystemId = target.systemId;
        }
        setTimeout(() => {
            const el = document.querySelector(".o_avqb_search_input.o_avqb_active");
            if (el) {
                el.focus();
            }
        }, 30);
    }
    closeSearch() {
        setTimeout(() => {
            const s = this.state.search;
            if (s && !s.keep && !document.activeElement?.closest?.(".o_avqb_search")) {
                this.state.search = null;
            }
        }, 200);
    }
    onSearchInput(ev) {
        const s = this.state.search;
        s.q = ev.target.value;
        clearTimeout(this.searchTimer);
        this.searchTimer = setTimeout(() => this.runSearch(), 180);
    }
    parseQty(q) {
        const m = q.match(/^\s*(\d+)\s*(?:x\s+|\s+)(?!(?:in|inch|inches|"|ft|feet|foot|'|w|watt|watts|ch|channel|channels|port|ports|u|ru|mm|cm|m|k|hz|ohm|ohms|v|zone|zones|way)\b)(.+)$/i);
        return m ? { qty: parseInt(m[1]), q: m[2] } : { qty: 1, q };
    }
    async runSearch() {
        const s = this.state.search;
        if (!s) {
            return;
        }
        const { qty, q } = this.parseQty(s.q);
        s.qty = qty;
        if (!q.trim()) {
            s.results = [];
            return;
        }
        s.busy = true;
        const results = await this.orm.call("sale.order", "av_builder_search", [q, 10]);
        if (this.state.search === s || (this.state.search && this.state.search.q === s.q)) {
            this.state.search.results = results;
            this.state.search.hi = 0;
            this.state.search.busy = false;
        }
    }
    onSearchKey(ev) {
        const s = this.state.search;
        if (!s) {
            return;
        }
        const n = s.results.length;
        if (ev.key === "ArrowDown") {
            s.hi = Math.min(n, s.hi + 1);
            ev.preventDefault();
        } else if (ev.key === "ArrowUp") {
            s.hi = Math.max(0, s.hi - 1);
            ev.preventDefault();
        } else if (ev.key === "Enter") {
            ev.preventDefault();
            if (s.hi < n) {
                this.pickResult(s.results[s.hi]);
            } else if (s.q.trim()) {
                this.openCreateProduct(this.parseQty(s.q).q, s.target);
            }
        } else if (ev.key === "Escape") {
            this.state.search = null;
        }
    }
    async pickResult(card, vendorPricingId = false) {
        const s = this.state.search;
        const target = s.target;
        const qty = s.qty || 1;
        let res;
        if (target.mode === "alternate") {
            await this.call("add_alternate", { line_id: target.lineId, product_tmpl_id: card.id,
                                               vendor_pricing_id: vendorPricingId || false });
            this.state.search = null;
            return;
        }
        if (target.mode === "accessory") {
            res = await this.call("add_product", { product_tmpl_id: card.id, parent_id: target.lineId, qty,
                                                   vendor_pricing_id: vendorPricingId || false });
            this.state.search = null;
            return;
        }
        res = target.mode === "system"
            ? await this.call("add_product", { product_tmpl_id: card.id, system_id: target.systemId, unassigned: true, qty,
                                                vendor_pricing_id: vendorPricingId || false })
            : await this.call("add_product", { product_tmpl_id: card.id, room_id: target.roomId, qty,
                                                vendor_pricing_id: vendorPricingId || false });
        if (res.recommendations && res.recommendations.length) {
            this.state.recs = { [res.line_id]: res.recommendations };
        }
        // stay in the same room's search box for the next item (Portal/D-Tools quick add)
        this.state.search = { target, q: "", results: [], hi: 0, busy: false, qty: 1 };
        setTimeout(() => document.querySelector(".o_avqb_search_input.o_avqb_active")?.focus(), 30);
        this.flash(res.line_id);
    }
    flash(lineId) {
        setTimeout(() => {
            const row = document.querySelector(`tr[data-line-id="${lineId}"]`);
            if (row) {
                row.classList.add("o_avqb_flash");
                setTimeout(() => row.classList.remove("o_avqb_flash"), 1500);
            }
        }, 50);
    }

    // ------------------------------------------------------------------ recommendations
    async addRecommendation(line, card) {
        await this.call("add_product", { product_tmpl_id: card.id, parent_id: line.id, qty: (card.qty || 1) * (card.kind === "labor" ? line.qty : 1) });
        this.state.recs[line.id] = (this.state.recs[line.id] || []).filter((c) => c.id !== card.id);
    }
    async addAllRecommendations(line) {
        for (const card of [...(this.state.recs[line.id] || [])]) {
            if (card.kind !== "labor") {
                await this.addRecommendation(line, card);
            }
        }
    }
    dismissRecs(line) {
        delete this.state.recs[line.id];
    }
    async showRecs(line) {
        const res = await this.orm.call("sale.order", "av_builder_call", [[this.orderId], "recommendations", { line_id: line.id }]);
        this.setData(res);
        this.state.recs = { [line.id]: res.result.recommendations };
        if (!res.result.recommendations.length) {
            this.notification.add(_t("No recommendations yet for %s. Add some on the product (Quoting tab) or quote it with accessories once.", line.name), { type: "info" });
        }
    }

    // ------------------------------------------------------------------ line edits
    async updateLine(line, vals) {
        await this.call("update_line", { line_id: line.id, ...vals });
    }
    onQty(line, ev) {
        const v = parseFloat(ev.target.value);
        if (!isNaN(v)) {
            this.updateLine(line, { qty: v });
        }
    }
    onPrice(line, ev) {
        const v = parseFloat(String(ev.target.value).replace(/[^0-9.\-]/g, ""));
        if (!isNaN(v)) {
            this.updateLine(line, { price_unit: v });
        }
    }
    onDiscount(line, ev) {
        const v = parseFloat(String(ev.target.value).replace(/[^0-9.\-]/g, "")) || 0;
        this.updateLine(line, { discount_mode: line.discount_mode, discount_value: v });
    }
    toggleDiscountMode(line) {
        const mode = line.discount_mode === "pct" ? "amount" : "pct";
        const value = mode === "amount"
            ? Math.round(line.price_unit * line.qty * line.discount) / 100
            : line.discount;
        this.updateLine(line, { discount_mode: mode, discount_value: value });
    }
    discountValue(line) {
        return line.discount_mode === "amount" ? this.num(line.discount_amount) : this.num(line.discount, 2).replace(/\.00$/, "");
    }
    priceAt(line, basis) {
        const v = basis === "msrp" ? line.msrp : basis === "map" ? line.map : line.cost;
        if (v) {
            this.updateLine(line, { price_unit: v });
        }
    }
    onHours(line, ev) {
        this.updateLine(line, { hours: parseFloat(ev.target.value) || 0 });
    }
    onVendor(line, ev) {
        const val = ev.target.value;
        if (val === "new") {
            ev.target.value = line.vendor_pricing_id || "";
            this.openVendorModal(line);
            return;
        }
        if (val) {
            this.updateLine(line, { vendor_pricing_id: parseInt(val) });
        }
    }
    async deleteLine(line) {
        await this.call("delete_line", { line_id: line.id });
    }
    async selectAlternate(alt) {
        await this.call("select_alternate", { alternate_id: alt.id });
    }
    async removeAlternate(alt) {
        await this.call("remove_alternate", { alternate_id: alt.id });
    }

    // ------------------------------------------------------------------ include in factors / manual labor
    isEquip(line) {
        return ["equipment", "accessory", "custom"].includes(line.kind);
    }
    isExcluded(line) {
        return this.isEquip(line) && line.factor_state === "none";
    }
    toggleInclude(line, ev) {
        // master: partial -> all on; all on -> all off; all off -> all on
        const on = line.factor_state !== "all";
        ev.target.checked = on;
        this.updateLine(line, { include_factors: on });
    }
    chipsOf(line) {
        const f = this.state.data.factors;
        const chips = [
            { key: "extras", label: "E", cls: "e", title: `Extras / parts / smalls ${f.extras_pct}%`, on: line.fx.extras },
            { key: "labor", label: "L", cls: "l", title: `Labor ${f.labor_pct}%`, on: line.fx.labor },
            { key: "shipping", label: "S", cls: "s", title: `Shipping ${f.shipping_pct}%`, on: line.fx.shipping },
        ];
        for (const o of f.other) {
            chips.push({ key: `f${o.id}`, factorId: o.id, label: (o.name || "?").trim().charAt(0).toUpperCase() || "X",
                         cls: "x", title: `${o.name} ${o.pct}%`, on: !line.fx_off_ids.includes(o.id) });
        }
        return chips;
    }
    offNames(line) {
        return this.chipsOf(line).filter((c) => !c.on).map((c) => c.factorId ? c.title.replace(/ [\d.]+%$/, "") : c.key).join(", ");
    }
    toggleChip(line, chip) {
        if (chip.factorId) {
            this.updateLine(line, { fx_factors: { [chip.factorId]: !chip.on } });
        } else {
            this.updateLine(line, { fx: { [chip.key]: !chip.on } });
        }
    }
    openQuickLabor(target) {
        const f = this.state.data.factors;
        const key = this.qlKey(target);
        if (this.state.quickLabor && this.state.quickLabor.key === key) {
            this.state.quickLabor = null;
            return;
        }
        this.state.quickLabor = { key, ...target, hours: "0.1", description: "Setup", rate: String(f.labor_rate) };
    }
    isQuickLabor(target) {
        const q = this.state.quickLabor;
        return q && q.key === this.qlKey(target);
    }
    qlKey(target) {
        return target.lineId ? `l${target.lineId}` : target.systemId ? `s${target.systemId}` : `r${target.roomId}`;
    }
    get quickLaborTotal() {
        const q = this.state.quickLabor;
        return q ? (parseFloat(q.hours) || 0) * (parseFloat(q.rate) || 0) : 0;
    }
    setQuickLabor(key, ev) {
        this.state.quickLabor[key] = ev.target.value;
    }
    async addQuickLabor() {
        const q = this.state.quickLabor;
        const hours = parseFloat(q.hours);
        if (!hours || hours <= 0) {
            this.notification.add(_t("Enter the hours, e.g. 0.1"), { type: "warning" });
            return;
        }
        const res = await this.call("add_manual_labor", {
            hours,
            description: q.description,
            rate: parseFloat(q.rate),
            parent_id: q.lineId || false,
            room_id: q.roomId || false,
            system_id: q.systemId || false,
        });
        this.state.quickLabor = null;
        if (res && res.line_id) {
            this.flash(res.line_id);
        }
    }
    onQuickLaborKey(ev) {
        if (ev.key === "Enter") {
            this.addQuickLabor();
        } else if (ev.key === "Escape") {
            this.state.quickLabor = null;
        }
    }

    // ------------------------------------------------------------------ factors / header
    factorValue(key, server) {
        return key in this.state.fdraft ? this.state.fdraft[key] : this.num(server, 2).replace(/\.?0+$/, "");
    }
    /** Live: totals recalc ~300 ms after each keystroke; the typed text stays put while saving. */
    onFactorInput(key, ev, payload) {
        const text = ev.target.value;
        this.state.fdraft[key] = text;
        clearTimeout(this.factorTimers[key]);
        const v = parseFloat(text);
        if (isNaN(v) || v < 0) {
            return;
        }
        this.factorTimers[key] = setTimeout(() => this.saveFactor(key, v, payload), 300);
    }
    async saveFactor(key, v, payload) {
        if (payload) {
            await this.call("update_factor", { ...payload, pct: v });
        } else {
            await this.call("set_factors", { [key]: v });
        }
    }
    onFactorBlur(key) {
        // let the last debounced save land, then show the server value again
        setTimeout(() => delete this.state.fdraft[key], 400);
    }
    async setFactor(key, ev) {
        const v = parseFloat(ev.target.value);
        if (!isNaN(v)) {
            await this.call("set_factors", { [key]: v });
        }
    }
    async addFactor() {
        await this.call("add_factor", { name: _t("Other factor"), pct: 1, base: "equipment" });
    }
    async renameFactor(f, ev) {
        await this.call("update_factor", { factor_id: f.id, name: ev.target.value });
    }
    async setFactorBase(f, ev) {
        await this.call("update_factor", { factor_id: f.id, base: ev.target.value });
    }
    async removeFactor(f) {
        await this.call("remove_factor", { factor_id: f.id });
    }
    async resetFactors() {
        this.state.fdraft = {};
        await this.call("reset_factors");
    }
    get factorsAreDefault() {
        const f = this.state.data.factors;
        return f.extras_pct === f.defaults.extras_pct && f.labor_pct === f.defaults.labor_pct
            && f.shipping_pct === f.defaults.shipping_pct;
    }
    async toggleFactors() {
        await this.call("set_factors", { enabled: !this.state.data.factors.enabled });
    }
    async setTitle(ev) {
        await this.call("set_title", { title: ev.target.value });
    }
    // ---- v1.11: next step top right + "Other actions"; open a product from its line
    toggleOtherActions(ev) {
        ev && ev.stopPropagation();
        this.state.otherActions = !this.state.otherActions;
    }
    async sendForApproval() {
        this.state.otherActions = false;
        const act = await this.orm.call("sale.order", "action_av_send_for_approval", [[this.orderId]]);
        await this.action.doAction(act, { onClose: () => this.load() });
    }
    markApproved() {
        this.state.otherActions = false;
        this.dialogSvc.add(ConfirmationDialog, {
            title: _t("Mark manually approved"),
            body: _t("Mark this quote as approved by the client (confirms it as a sales order)?"),
            confirmLabel: _t("Mark approved"),
            confirm: async () => {
                await this.orm.call("sale.order", "action_av_mark_approved", [[this.orderId]]);
                await this.load();
            },
            cancel: () => {},
        });
    }
    openProduct(line) {
        if (!line.product_tmpl_id) {
            return;
        }
        this.action.doAction({ type: "ir.actions.act_window", res_model: "product.template", res_id: line.product_tmpl_id,
                               views: [[false, "form"]], target: "current" });
    }
    productImage(line) {
        return `/web/image/product.template/${line.product_tmpl_id}/image_128`;
    }
    openForm() {
        this.action.doAction({ type: "ir.actions.act_window", res_model: "sale.order", res_id: this.orderId,
                               views: [[false, "form"]], target: "current" });
    }
    async printQuote() {
        await this.action.doAction("sale.action_report_saleorder", {
            additionalContext: { active_ids: [this.orderId], active_id: this.orderId, active_model: "sale.order" },
        });
    }

    // ------------------------------------------------------------------ modals
    async loadLists() {
        const [brand, type, vendor] = await Promise.all([
            this.orm.call("sale.order", "av_builder_lookup", ["brand", "", 300]),
            this.orm.call("sale.order", "av_builder_lookup", ["type", "", 300]),
            this.orm.call("sale.order", "av_builder_lookup", ["vendor", "", 300]),
        ]);
        Object.assign(this.state.lists, { brand, type, vendor });
    }
    guessProduct(phrase) {
        const words = (phrase || "").trim().split(/\s+/).filter(Boolean);
        const brands = this.state.lists.brand.map((b) => b.name);
        let brand = "";
        let rest = words;
        for (const n of [3, 2, 1]) {
            const cand = words.slice(0, n).join(" ").toLowerCase();
            const hit = brands.find((b) => b.toLowerCase() === cand);
            if (hit) {
                brand = hit;
                rest = words.slice(n);
                break;
            }
        }
        const idx = rest.findIndex((w) => /\d/.test(w));
        let mpn = "";
        let kind = "";
        if (idx >= 0) {
            let start = idx;
            while (start > (brand ? 0 : 1) && /^[A-Z][A-Z-]{0,5}$/.test(rest[start - 1])) {
                start--;
            }
            mpn = rest.slice(start, idx + 1).join(" ").toUpperCase();
            if (!brand && start > 0) {
                brand = rest.slice(0, start).join(" ");
            }
            kind = rest.slice(idx + 1).join(" ");
        } else {
            kind = rest.join(" ");
        }
        return { brand, mpn, kind };
    }
    async openCreateProduct(phrase, target, prefill = null) {
        await this.loadLists();
        const g = prefill || this.guessProduct(phrase);
        this.state.modal = {
            type: "product",
            target: target || (this.state.view === "system" && this.state.activeSystemId
                ? { mode: "system", systemId: this.state.activeSystemId }
                : { mode: "room", roomId: this.state.activeRoomId }),
            vals: {
                name: g.name || "", brand: g.brand || "", mpn: g.mpn || g.model || "", equipment_type: g.kind || "",
                keywords: "", is_labor: false, labor_hours: 0, description: "",
                vendor_name: "", vendor_sku: "", dealer_cost: "", map_price: "", msrp: "",
                qty: (this.state.search && this.state.search.qty) || prefill?.qty || 1,
            },
            command: prefill?.command || null,
        };
        this.state.search = null;
    }
    async openVendorModal(line) {
        await this.loadLists();
        this.state.modal = {
            type: "vendor", line,
            vals: { name: "", vendor_sku: line.mpn || "", dealer_cost: "", map_price: line.map || "", msrp: line.msrp || "",
                    email: "", phone: "" },
        };
    }
    openCustomerModal() {
        this.state.modal = { type: "customer", q: "", results: [] };
    }
    // ---- v1.10: long text -> one line + "See more"; mobile totals bar ----
    isLongText(t) {
        t = t || "";
        return t.length > 18 || t.includes("\n");  // v1.10.1: anything that can be cut off gets "See more"
    }
    shortText(t) {
        return (t || "").split("\n")[0].slice(0, 400);  // CSS ellipsis does the cutting
    }
    showDescription(line) {
        const title = [line.brand, line.mpn].filter(Boolean).join(" ") || _t("Description");
        this.state.descView = { title, text: line.name || "" };
    }
    closeDescription() {
        this.state.descView = null;
    }
    toggleSide() {
        this.state.sideOpen = !this.state.sideOpen;
    }
    closeModal() {
        this.state.modal = null;
    }
    setModal(key, ev) {
        const t = ev.target;
        this.state.modal.vals[key] = t.type === "checkbox" ? t.checked : t.value;
    }
    async saveProduct() {
        const m = this.state.modal;
        const v = m.vals;
        if (!v.name.trim() && !v.mpn.trim()) {
            this.notification.add(_t("Give the product a name or a model number."), { type: "warning" });
            return;
        }
        const payload = {
            name: v.name.trim() || false, brand: v.brand.trim() || false, mpn: v.mpn.trim() || false,
            equipment_type: v.equipment_type.trim() || false, keywords: v.keywords || false,
            is_labor: !!v.is_labor, labor_hours: parseFloat(v.labor_hours) || 0, description: v.description || false,
            vendor_name: v.vendor_name.trim() || false, vendor_sku: v.vendor_sku || false,
            dealer_cost: parseFloat(v.dealer_cost) || 0, map_price: parseFloat(v.map_price) || 0,
            msrp: parseFloat(v.msrp) || 0, qty: parseFloat(v.qty) || 1,
        };
        if (m.command) {
            Object.assign(payload, { command_id: m.command.id, action_index: m.command.index, add: false });
        } else if (m.target.mode === "alternate") {
            payload.add = false;
        } else if (m.target.mode === "accessory") {
            payload.parent_id = m.target.lineId;
        } else if (m.target.mode === "system") {
            Object.assign(payload, { system_id: m.target.systemId, unassigned: true });
        } else {
            payload.room_id = m.target.roomId || this.state.activeRoomId || false;
        }
        const res = await this.call("create_product", payload);
        if (m.target.mode === "alternate" && !m.command) {
            await this.call("add_alternate", { line_id: m.target.lineId, product_tmpl_id: res.product_tmpl_id });
        }
        this.state.modal = null;
        if (res.line_id) {
            this.flash(res.line_id);
        }
        this.notification.add(_t("Product created and added to the catalog."), { type: "success" });
    }
    async saveVendor() {
        const m = this.state.modal;
        const v = m.vals;
        await this.call("create_vendor", {
            name: v.name, product_tmpl_id: m.line.product_tmpl_id, line_id: m.line.id,
            vendor_sku: v.vendor_sku || false, dealer_cost: parseFloat(v.dealer_cost) || 0,
            map_price: parseFloat(v.map_price) || 0, msrp: parseFloat(v.msrp) || 0,
            email: v.email || false, phone: v.phone || false,
        });
        this.state.modal = null;
    }
    async customerSearch(ev) {
        const m = this.state.modal;
        m.q = ev.target.value;
        m.results = m.q ? await this.orm.call("sale.order", "av_builder_lookup", ["customer", m.q, 8]) : [];
    }
    async setCustomer(partnerId, name) {
        await this.call("set_partner", partnerId ? { partner_id: partnerId } : { partner_name: name });
        this.state.modal = null;
    }

    // ------------------------------------------------------------------ dictation
    onCmdKey(ev) {
        if (ev.key === "Enter" && !ev.shiftKey) {
            ev.preventDefault();
            this.runCommand();
        }
    }
    async runCommand() {
        const text = this.state.cmdText.trim();
        if (!text) {
            return;
        }
        const bySystem = this.state.view === "system";
        await this.call("command", {
            text,
            room_id: bySystem ? false : (this.state.activeRoomId || false),
            system_id: bySystem ? (this.state.activeSystemId || false) : false,
            preview: this.state.cmdPreview,
        });
        this.state.cmdText = "";
        const cmd = this.state.data.commands[0];
        if (cmd && cmd.state === "applied") {
            this.notification.add(cmd.message, { type: "success" });
        }
    }
    toggleMic() {
        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!SR) {
            this.notification.add(_t("This browser has no speech-to-text. Use Chrome or Edge, or type the command."), { type: "warning" });
            return;
        }
        if (this.state.listening && this.recognition) {
            this.recognition.stop();
            return;
        }
        const rec = new SR();
        rec.lang = navigator.language || "en-US";
        rec.interimResults = true;
        rec.continuous = false;
        const before = this.state.cmdText ? this.state.cmdText.trim() + " " : "";
        rec.onresult = (e) => {
            let text = "";
            for (let i = 0; i < e.results.length; i++) {
                text += e.results[i][0].transcript;
            }
            this.state.cmdText = before + text;
        };
        rec.onend = () => {
            this.state.listening = false;
            if (this.state.cmdText.trim()) {
                this.runCommand();
            }
        };
        rec.onerror = () => {
            this.state.listening = false;
        };
        this.recognition = rec;
        this.state.listening = true;
        rec.start();
    }
    actionChoice(cmd, idx, ev) {
        cmd._choices = cmd._choices || {};
        cmd._choices[idx] = ev.target.value;
    }
    toggleAction(cmd, idx, ev) {
        cmd._choices = cmd._choices || {};
        if (!ev.target.checked) {
            cmd._choices[idx] = "skip";
        } else {
            delete cmd._choices[idx];
        }
    }
    async applyCommand(cmd) {
        await this.call("command_apply", { command_id: cmd.id, choices: cmd._choices || {} });
    }
    async undoCommand(cmd) {
        await this.call("command_undo", { command_id: cmd.id });
    }
    async dismissCommand(cmd) {
        await this.call("command_dismiss", { command_id: cmd.id });
    }
    async askBot(cmd) {
        await this.call("command_to_bot", { command_id: cmd.id });
    }
    createFromCommand(cmd, idx, action) {
        const g = action.new_product || {};
        this.openCreateProduct(action.phrase || "", null, {
            brand: g.brand, model: g.model, kind: g.kind, name: g.name, qty: action.qty,
            command: { id: cmd.id, index: idx },
        });
    }

    // ------------------------------------------------------------------ drag & drop
    armDrag(kind, ev) {
        this.dragArmed = kind;
        ev.stopPropagation();
    }
    onDragStart(kind, item, ev) {
        if (this.dragArmed !== kind) {
            ev.preventDefault();
            return;
        }
        this.drag = { kind, item, ids: kind === "line" ? this.lineIdsFor(item) : [] };
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", `${kind}:${item.id}`);
    }
    onDragEnd() {
        this.drag = null;
        this.dragArmed = false;
        this.state.dropTarget = null;
    }
    onDragOver(kind, item, ev) {
        if (!this.drag) {
            return;
        }
        const d = this.drag;
        const ok = (d.kind === "room" && kind === "room") || (d.kind === "system" && kind === "system") ||
            (d.kind === "line" && ["line", "roombody", "roomchip", "sysbody"].includes(kind));
        if (!ok) {
            return;
        }
        ev.preventDefault();
        ev.stopPropagation();
        const rect = ev.currentTarget.getBoundingClientRect();
        const after = ["roombody", "roomchip", "sysbody"].includes(kind) ? true : ev.clientY > rect.top + rect.height / 2;
        const key = `${kind}-${item.id}-${after ? "a" : "b"}`;
        if (this.state.dropTarget !== key) {
            this.state.dropTarget = key;
        }
    }
    dropClass(kind, item) {
        const t = this.state.dropTarget;
        if (!t) {
            return "";
        }
        if (t === `${kind}-${item.id}-b`) {
            return "o_avqb_drop_before";
        }
        if (t === `${kind}-${item.id}-a`) {
            return kind === "roomchip" ? "o_avqb_drop_chip" : "o_avqb_drop_after";
        }
        return "";
    }
    async onDrop(kind, item, ev) {
        ev.preventDefault();
        const d = this.drag;
        const after = (this.state.dropTarget || "").endsWith("-a");
        this.onDragEnd();
        if (!d) {
            return;
        }
        if (d.kind === "room" && kind === "room") {
            if (d.item.id === item.id) {
                return;
            }
            const ids = this.rooms.map((r) => r.id).filter((id) => id !== d.item.id);
            let pos = ids.indexOf(item.id) + (after ? 1 : 0);
            ids.splice(pos, 0, d.item.id);
            await this.call("reorder_rooms", { room_ids: ids });
            return;
        }
        if (d.kind === "system" && kind === "system") {
            if (d.item.id === item.id) {
                return;
            }
            const ids = this.systems.map((s) => s.id).filter((id) => id !== d.item.id);
            ids.splice(ids.indexOf(item.id) + (after ? 1 : 0), 0, d.item.id);
            await this.call("reorder_systems", { system_ids: ids });
            return;
        }
        if (d.kind !== "line") {
            return;
        }
        const line = d.item;
        const many = d.ids && d.ids.length > 1;
        if (kind === "roomchip") {
            // room strip: drop one or many lines on a room (or on Unassigned)
            await this.assign(d.ids, item.id ? { room_id: item.id } : { unassign_room: true });
            return;
        }
        if (kind === "sysbody") {
            if (many) {
                await this.assign(d.ids, item.id ? { system_id: item.id } : { no_system: true });
                return;
            }
            const ids = this.linesOfSystem(item.id).map((l) => l.id).filter((id) => id !== line.id);
            ids.push(line.id);
            await this.call("reorder_system_lines", { system_id: item.id || false, line_ids: ids });
            return;
        }
        if (many && kind === "roombody") {
            await this.assign(d.ids, item.id ? { room_id: item.id } : { unassign_room: true });
            return;
        }
        if (kind === "roombody") {
            const ids = this.linesOf(item.id).map((l) => l.id).filter((id) => id !== line.id);
            ids.push(line.id);
            await this.call("reorder_lines", { room_id: item.id, line_ids: ids });
            return;
        }
        const target = item;
        if (target.id === line.id) {
            return;
        }
        if (line.parent_id && target.parent_id === line.parent_id) {
            const ids = this.childrenOf(line.parent_id).map((l) => l.id).filter((id) => id !== line.id);
            ids.splice(ids.indexOf(target.id) + (after ? 1 : 0), 0, line.id);
            await this.call("reorder_lines", { room_id: target.room_id, line_ids: ids, parent_id: line.parent_id });
            return;
        }
        const anchor = target.parent_id ? this.state.data.lines.find((l) => l.id === target.parent_id) : target;
        if (many) {
            await this.assign(d.ids, this.state.view === "system"
                ? (anchor.system_id ? { system_id: anchor.system_id } : { no_system: true })
                : (anchor.room_id ? { room_id: anchor.room_id } : { unassign_room: true }));
            return;
        }
        if (this.state.view === "system") {
            const sids = this.linesOfSystem(anchor.system_id || false).map((l) => l.id).filter((id) => id !== line.id);
            sids.splice(sids.indexOf(anchor.id) + (after || target.parent_id ? 1 : 0), 0, line.id);
            await this.call("reorder_system_lines", { system_id: anchor.system_id || false, line_ids: sids });
            return;
        }
        const ids = this.linesOf(anchor.room_id).map((l) => l.id).filter((id) => id !== line.id);
        ids.splice(ids.indexOf(anchor.id) + (after || target.parent_id ? 1 : 0), 0, line.id);
        await this.call("reorder_lines", { room_id: anchor.room_id, line_ids: ids });
    }
}

registry.category("actions").add("av_quote_builder", AvQuoteBuilder);
