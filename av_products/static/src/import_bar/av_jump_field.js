/** v1.10.2: "Pick the vendor" button in the import bottom bar: scrolls up to the Vendor field, opens it and
 *  highlights it, instead of a silent failure when Approve & Import cannot run yet. */
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { Component } from "@odoo/owl";

export class AvJumpToField extends Component {
    static template = "av_products.AvJumpToField";
    static props = { ...standardFieldProps, target: { type: String, optional: true }, label: { type: String, optional: true } };

    get label() {
        return this.props.label || "Pick the vendor";
    }

    jump(ev) {
        ev.preventDefault();
        const form = ev.target.closest(".o_form_view") || document;
        const field = form.querySelector(`.o_field_widget[name="${this.props.target || "vendor_id"}"]`);
        if (!field) {
            return;
        }
        field.scrollIntoView({ behavior: "smooth", block: "center" });
        const row = field.closest(".o_wrap_field, .o_cell") || field;
        row.classList.add("o_av_jump_flash");
        setTimeout(() => row.classList.remove("o_av_jump_flash"), 2600);
        const input = field.querySelector("input");
        if (input) {
            setTimeout(() => {
                input.focus();
                input.click();
            }, 350);
        }
    }
}

registry.category("fields").add("av_jump_to_field", {
    component: AvJumpToField,
    supportedTypes: ["selection", "char", "boolean", "integer"],
    extractProps: ({ options }) => ({ target: options.target, label: options.label }),
});
