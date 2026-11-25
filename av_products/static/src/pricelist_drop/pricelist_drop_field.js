/** "Import Price List" drop zone: drop files anywhere on the box (or click),
 *  they upload, the record saves and is queued for Grok Bot automatically,
 *  and the form refreshes itself until the preview is ready. */
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useFileUploader } from "@web/core/utils/files";
import {
    Many2ManyBinaryField,
    many2ManyBinaryField,
} from "@web/views/fields/many2many_binary/many2many_binary_field";
import { onWillUnmount, useState } from "@odoo/owl";

export class AvPricelistDropField extends Many2ManyBinaryField {
    static template = "av_products.PricelistDropField";

    setup() {
        super.setup();
        this.uploadFiles = useFileUploader();
        this.dropState = useState({ over: false, busy: false });
        this.timer = setInterval(() => this.poll(), 8000);
        onWillUnmount(() => clearInterval(this.timer));
    }

    get state() {
        return this.props.record.data.state;
    }

    async poll() {
        const record = this.props.record;
        if (this.state !== "queued" || !record.resId || this.dropState.busy) {
            return;
        }
        try {
            await this.orm.call(record.resModel, "action_refresh", [[record.resId]]);
            await record.load();
        } catch {
            // ignore transient errors; next tick retries
        }
    }

    onDragOver(ev) {
        if (ev.dataTransfer && [...ev.dataTransfer.types].includes("Files")) {
            ev.preventDefault();
            this.dropState.over = true;
        }
    }

    onDragLeave() {
        this.dropState.over = false;
    }

    async onDrop(ev) {
        ev.preventDefault();
        ev.stopPropagation();
        this.dropState.over = false;
        const files = [...((ev.dataTransfer && ev.dataTransfer.files) || [])];
        if (!files.length || this.props.readonly) {
            return;
        }
        this.dropState.busy = true;
        try {
            const params = {
                csrf_token: odoo.csrf_token,
                ufile: files,
                model: this.props.record.resModel,
                id: this.props.record.resId || 0,
            };
            const uploaded = await this.uploadFiles("/web/binary/upload_attachment", params);
            if (uploaded) {
                await this.afterUpload(uploaded);
            }
        } finally {
            this.dropState.busy = false;
        }
    }

    async onFileUploaded(files) {
        this.dropState.busy = true;
        try {
            await this.afterUpload(files);
        } finally {
            this.dropState.busy = false;
        }
    }

    async afterUpload(files) {
        for (const file of files) {
            if (file.error) {
                this.notification.add(file.error, { title: _t("Uploading error"), type: "danger" });
                return;
            }
            await this.operations.saveRecord([file.id]);
        }
        // Saving queues the file for Grok Bot (server side, no extra click).
        await this.props.record.save();
        this.notification.add(_t("Got it - Grok Bot is reading the price list."), { type: "success" });
    }
}

export const avPricelistDropField = {
    ...many2ManyBinaryField,
    component: AvPricelistDropField,
    fieldDependencies: [{ name: "state", type: "selection" }],
};

registry.category("fields").add("av_pricelist_drop", avPricelistDropField);
