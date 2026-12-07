/** @odoo-module **/
import { registry } from "@web/core/registry";
import { Component, onWillStart, onWillUpdateProps, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

function buildTree(files) {
    const root = { name: "", path: "", children: {}, files: [] };
    for (const file of files || []) {
        const parts = (file.folder_path || "").split("/").filter(Boolean);
        let node = root;
        let currentPath = "";
        for (const part of parts) {
            currentPath = currentPath ? `${currentPath}/${part}` : part;
            if (!node.children[part]) {
                node.children[part] = { name: part, path: currentPath, children: {}, files: [] };
            }
            node = node.children[part];
        }
        node.files.push(file);
    }
    const flattenNode = (node) => ({
        name: node.name,
        path: node.path,
        folders: Object.values(node.children)
            .sort((a, b) => a.name.localeCompare(b.name))
            .map(flattenNode),
        files: [...node.files].sort((a, b) => a.filename.localeCompare(b.filename)),
    });
    return flattenNode(root);
}

class FedexCodeExplorer extends Component {
    static template = "fedex_repository.CodeExplorer";
    static props = { ...standardFieldProps };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.state = useState({
            loading: false,
            loadingFile: false,
            repo: null,
            files: [],
            tree: { folders: [], files: [] },
            expanded: {},
            filter: "",
            selectedFileId: null,
            preview: null,
            copied: false,
        });
        this._lastKey = null;

        onWillStart(() => this.loadRepo(this.props.record?.resId, this.props.record?.data?.[this.props.name]));
        onWillUpdateProps((nextProps) => {
            const resId = nextProps.record?.resId;
            const key = `${resId}:${nextProps.record?.data?.[nextProps.name] || ""}`;
            if (key !== this._lastKey) {
                this.loadRepo(resId, nextProps.record?.data?.[nextProps.name]);
            }
        });
    }

    async loadRepo(resId, stateValue) {
        this._lastKey = `${resId}:${stateValue || ""}`;
        if (!resId) {
            this.state.repo = null;
            this.state.files = [];
            this.state.tree = { folders: [], files: [] };
            this.state.preview = null;
            return;
        }
        this.state.loading = true;
        try {
            const payload = await this.orm.call("fedex.code.repo", "get_explorer_payload", [[resId]]);
            this.state.repo = payload.repo;
            this.state.files = payload.files || [];
            this.state.tree = buildTree(this.state.files);
            // Expand top-level folders by default
            const nextExpanded = { ...this.state.expanded };
            for (const f of this.state.tree.folders) {
                if (!(f.path in nextExpanded)) {
                    nextExpanded[f.path] = true;
                }
            }
            this.state.expanded = nextExpanded;
            // Auto-select README or first notebook/code file
            if (this.state.files.length) {
                const existing = this.state.files.find((f) => f.id === this.state.selectedFileId);
                const preferred =
                    existing ||
                    this.state.files.find((f) => f.filename.toLowerCase() === "readme.md") ||
                    this.state.files.find((f) => f.extension === "ipynb") ||
                    this.state.files.find((f) => f.is_text) ||
                    this.state.files[0];
                await this.selectFile(preferred);
            } else {
                this.state.selectedFileId = null;
                this.state.preview = null;
            }
        } catch (_err) {
            this.state.preview = null;
        } finally {
            this.state.loading = false;
        }
    }

    async selectFile(file) {
        if (!file || !this.state.repo) {
            return;
        }
        this.state.selectedFileId = file.id;
        this.state.loadingFile = true;
        this.state.copied = false;
        try {
            this.state.preview = await this.orm.call("fedex.code.repo", "get_file_preview", [[this.state.repo.id], file.id]);
        } catch (_err) {
            this.state.preview = null;
        } finally {
            this.state.loadingFile = false;
        }
    }

    toggleFolder(path) {
        this.state.expanded[path] = !this.state.expanded[path];
    }

    get filteredFiles() {
        const q = (this.state.filter || "").trim().toLowerCase();
        if (!q) {
            return [];
        }
        return this.state.files.filter((f) => f.path.toLowerCase().includes(q));
    }

    fileIcon(ext) {
        const map = {
            py: "fa-code text-primary",
            ipynb: "fa-book text-warning",
            md: "fa-file-text-o text-info",
            markdown: "fa-file-text-o text-info",
            json: "fa-file-code-o text-secondary",
            csv: "fa-table text-success",
            png: "fa-file-image-o text-danger",
            jpg: "fa-file-image-o text-danger",
            jpeg: "fa-file-image-o text-danger",
            svg: "fa-file-image-o text-danger",
        };
        return map[(ext || "").toLowerCase()] || "fa-file-text-o text-muted";
    }

    formatSize(bytes) {
        const b = Number(bytes || 0);
        if (b < 1024) return `${b} B`;
        if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
        return `${(b / (1024 * 1024)).toFixed(2)} MB`;
    }

    codeLines(text) {
        return String(text || "").split("\n");
    }

    async copyContent() {
        if (!this.state.preview?.content) return;
        try {
            await navigator.clipboard.writeText(this.state.preview.content);
            this.state.copied = true;
            this.notification.add("File content copied to clipboard.", { type: "success" });
        } catch (_err) {
            this.notification.add("Copy failed — browser denied clipboard access.", { type: "warning" });
        }
    }
}

registry.category("fields").add("fedex_code_explorer", {
    component: FedexCodeExplorer,
    supportedTypes: ["char"],
});
