/** v1.11: consistent action placement on AV screens.
 *  A form header that contains a button with class "o_av_primary" gets the AV layout:
 *  - desktop: the primary next step at the top RIGHT, an "Other actions" dropdown right beside it
 *    (buttons with "o_av_keep" stay visible next to it), the status bar moves to the left;
 *  - phone: the same buttons in a bar pinned to the bottom right (instead of Odoo's cog menu). */
import { patch } from "@web/core/utils/patch";
import { FormCompiler } from "@web/views/form/form_compiler";
import { StatusBarButtons } from "@web/views/form/status_bar_buttons/status_bar_buttons";

function avButtons(el) {
    // same children, same order as FormCompiler.compileHeader turns into slots
    // (fields go to the status area; always-invisible nodes are not compiled at all)
    return [...el.children].filter(
        (c) =>
            !(c.tagName.toLowerCase() === "field" && !c.classList.contains("btn")) &&
            !["1", "True"].includes(c.getAttribute("invisible"))
    );
}

patch(FormCompiler.prototype, {
    compileHeader(el, params) {
        // read the classes BEFORE compiling: the compiler strips them from the source nodes
        const flags = avButtons(el).map((c) => ({
            primary: c.classList.contains("o_av_primary"),
            keep: c.classList.contains("o_av_keep"),
        }));
        const res = super.compileHeader(el, params);
        if (!flags.some((f) => f.primary)) {
            return res;
        }
        if (params.asDropdownItems) {
            // phone cog menu: the buttons live in the pinned bar instead
            return res.ownerDocument.createElement("t");
        }
        res.classList.add("o_av_statusbar");
        const sbb = res.querySelector("StatusBarButtons");
        if (sbb) {
            sbb.removeAttribute("t-if");
            sbb.setAttribute("avLayout", "true");
            const slots = [...sbb.children];
            slots.forEach((slot, i) => {
                const f = flags[i];
                if (f && f.primary) {
                    slot.setAttribute("avPrimary", "true");
                }
                if (f && f.keep) {
                    slot.setAttribute("avKeep", "true");
                }
            });
        }
        return res;
    },
});

StatusBarButtons.props = { ...StatusBarButtons.props, avLayout: { type: Boolean, optional: true } };

patch(StatusBarButtons.prototype, {
    get avPrimarySlots() {
        const names = this.visibleSlotNames;
        const prim = names.filter((n) => this.props.slots[n].avPrimary);
        return prim.length ? prim : names.slice(0, 1);
    },
    get avKeepSlots() {
        const prim = this.avPrimarySlots;
        return this.visibleSlotNames.filter((n) => this.props.slots[n].avKeep && !prim.includes(n));
    },
    get avOtherSlots() {
        const shown = [...this.avPrimarySlots, ...this.avKeepSlots];
        return this.visibleSlotNames.filter((n) => !shown.includes(n));
    },
});
