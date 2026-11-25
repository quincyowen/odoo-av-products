/** v1.10.1: description fields.
 *  - Display (list rows, readonly forms): ONE line, ellipsis, readonly. "See more" shows whenever the text is longer
 *    than ~18 characters, has a line break, or is visibly cut off by the column. "See more" opens a window with the
 *    description text only (no import flags, no prices). Never an inner-scrolling textarea in a list.
 *  - Editable forms: a textarea that grows to fit the text (no tiny inner scroll). */
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Dialog } from "@web/core/dialog/dialog";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { Component, useEffect, useRef, useState } from "@odoo/owl";

export const SEE_MORE_CHARS = 18;

export class AvDescDialog extends Component {
    static template = "av_products.AvDescDialog";
    static components = { Dialog };
    static props = { title: String, text: String, close: Function };
}

export class AvDescField extends Component {
    static template = "av_products.AvDescField";
    static props = { ...standardFieldProps, listMode: { type: Boolean, optional: true } };

    setup() {
        this.dialog = useService("dialog");
        this.shortRef = useRef("short");
        this.editRef = useRef("edit");
        this.state = useState({ overflow: false });
        useEffect(() => {
            const el = this.shortRef.el;
            if (el) {
                const check = () => {
                    const over = el.scrollWidth > el.clientWidth + 1;
                    if (over !== this.state.overflow) {
                        this.state.overflow = over;
                    }
                };
                check();
                if (window.ResizeObserver) {
                    const ro = new ResizeObserver(check);
                    ro.observe(el);
                    return () => ro.disconnect();
                }
                return;
            }
            if (this.editRef.el) {
                this.autosize(this.editRef.el);
            }
        });
    }

    get text() {
        return this.props.record.data[this.props.name] || "";
    }

    get showDisplay() {
        return Boolean(this.props.listMode || this.props.readonly);
    }

    get firstLine() {
        return this.text.split("\n")[0].slice(0, 400);
    }

    get isLong() {
        return this.text.length > SEE_MORE_CHARS || this.text.includes("\n") || this.state.overflow;
    }

    seeMore(ev) {
        ev.preventDefault();
        ev.stopPropagation();
        const rec = this.props.record.data;
        const title = rec.mpn || rec.av_mpn || rec.display_name || "Description";
        this.dialog.add(AvDescDialog, { title: String(title), text: this.text });
    }

    autosize(ta) {
        ta.style.height = "auto";
        ta.style.height = ta.scrollHeight + 2 + "px";
    }

    onInput(ev) {
        this.autosize(ev.target);
    }

    onChange(ev) {
        this.props.record.update({ [this.props.name]: ev.target.value });
    }
}

registry.category("fields").add("av_desc", {
    component: AvDescField,
    supportedTypes: ["text", "char"],
    extractProps: ({ options }) => ({ listMode: Boolean(options && options.list) }),
});
