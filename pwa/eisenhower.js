// Local matrix view. Shares SATURN's home navigation and API.
(() => {
    const view = document.getElementById("matrix-view");
    const content = document.getElementById("matrix-content");
    const select = document.getElementById("matrix-select");
    const grid = document.getElementById("matrix-grid");
    const status = document.getElementById("matrix-status");
    const name = document.getElementById("matrix-name");
    const quadrants = [
        ["Q1", "Do", "Urgent and Important", "#f87171"],
        ["Q2", "Schedule", "Not Urgent and Important", "#4ade80"],
        ["Q3", "Delegate", "Urgent and Not Important", "#fbbf24"],
        ["Q4", "Eliminate", "Not Urgent and Not Important", "#94a3b8"],
    ];
    let matrices = [];
    let selectedId = null;
    let busy = false;
    let loaded = false;

    function element(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function button(text, action, danger = false) {
        const node = element("button",
            "list-control-button" + (danger ? " delete-list-button" : ""), text);
        node.type = "button";
        node.addEventListener("click", action);
        return node;
    }

    function report(message, error = false) {
        status.textContent = message;
        status.classList.toggle("error-message", error);
    }

    async function request(path = "", method = "GET", body) {
        const options = { method, cache: "no-store" };
        if (body !== undefined) {
            options.headers = {"Content-Type": "application/json"};
            options.body = JSON.stringify(body);
        }
        const response = await fetch("/api/matrices" + path, options);
        if (!response.ok) {
            const error = await response.json().catch(() => ({}));
            throw new Error(typeof error.detail === "string"
                ? error.detail : "Request failed (" + response.status + ").");
        }
        return response.json();
    }

    function syncControls() {
        for (const control of view.querySelectorAll("input, select, button")) {
            if (control.id === "matrix-back-button") continue;
            control.disabled = busy || !loaded;
        }
    }

    async function perform(operation, message, preserveDrafts = true) {
        if (busy) return;
        busy = true;
        syncControls();
        report("Saving...");
        try {
            await operation();
            render(preserveDrafts);
            report(message);
        } catch (error) {
            report(error.message || "Unable to reach SATURN.", true);
            // Undo optimistic checkbox/select changes without discarding drafts.
            render(true);
        } finally {
            busy = false;
            syncControls();
        }
    }

    function replaceMatrix(matrix) {
        const index = matrices.findIndex(item => item.id === matrix.id);
        if (index < 0) matrices.push(matrix);
        else matrices[index] = matrix;
    }

    function render(preserveDrafts = false) {
        const drafts = {};
        if (preserveDrafts) {
            for (const input of grid.querySelectorAll("[data-quadrant]")) {
                drafts[input.dataset.quadrant] = input.value;
            }
        }
        if (!matrices.some(matrix => matrix.id === selectedId)) {
            selectedId = matrices[0]?.id ?? null;
        }
        select.replaceChildren();
        grid.replaceChildren();
        content.classList.toggle("hidden", !selectedId);
        if (!selectedId) return;

        for (const matrix of matrices) {
            const option = element("option", "", matrix.name);
            option.value = matrix.id;
            select.append(option);
        }
        select.value = selectedId;
        const matrix = matrices.find(item => item.id === selectedId);
        const path = "/" + matrix.id;
        for (const [id, title, description, color] of quadrants) {
            const section = element("section", "matrix-quadrant");
            section.style.setProperty("--quadrant-color", color);
            section.append(element("h3", "", id + " — " + title),
                element("p", "", description));
            const list = element("ul", "matrix-task-list");
            for (const task of matrix.tasks.filter(item => item.quadrant === id)) {
                const taskPath = path + "/tasks/" + task.id;
                const update = (fields) => perform(async () => {
                    replaceMatrix(await request(taskPath, "PATCH", fields));
                }, "Task saved.");
                const item = element("li", "matrix-task" + (task.completed ? " completed" : ""));
                const label = element("label");
                const checkbox = element("input");
                checkbox.type = "checkbox";
                checkbox.checked = task.completed;
                checkbox.addEventListener("change", () => update({completed: checkbox.checked}));
                label.append(checkbox, element("span", "matrix-task-text", task.text));
                const controls = element("div", "matrix-task-controls");
                const edit = button("Edit", () => {
                    const value = window.prompt("Edit task", task.text);
                    if (value !== null && value.trim() && value.trim() !== task.text) {
                        update({text: value.trim()});
                    }
                });
                edit.setAttribute("aria-label", "Edit " + task.text);
                const move = element("select", "item-input");
                move.setAttribute("aria-label", "Move " + task.text);
                for (const [qid, label] of quadrants) {
                    const option = element("option", "", qid + " — " + label);
                    option.value = qid;
                    move.append(option);
                }
                move.value = id;
                move.addEventListener("change", () => update({quadrant: move.value}));
                const remove = button("Delete", () => {
                    perform(async () => {
                        replaceMatrix(await request(taskPath, "DELETE"));
                    }, "Task deleted.");
                }, true);
                remove.setAttribute("aria-label", "Delete " + task.text);
                controls.append(edit, move, remove);
                item.append(label, controls);
                list.append(item);
            }
            const form = element("form", "add-item-form");
            const input = element("input", "item-input");
            input.placeholder = "Add task...";
            input.required = true;
            input.maxLength = 500;
            input.dataset.quadrant = id;
            input.setAttribute("aria-label", "Add task to " + id);
            input.value = drafts[id] || "";
            const add = element("button", "add-item-button", "Add");
            add.type = "submit";
            form.append(input, add);
            form.addEventListener("submit", event => {
                event.preventDefault();
                const text = input.value.trim();
                if (!text) return;
                perform(async () => {
                    replaceMatrix(await request(path + "/tasks", "POST", {text, quadrant: id}));
                    input.value = "";
                }, "Task added.");
            });
            section.append(list, form);
            grid.append(section);
        }
    }

    document.getElementById("matrix-button").addEventListener("click", async () => {
        hideAllViews();
        view.classList.remove("hidden");
        if (busy) return;
        busy = true;
        loaded = false;
        syncControls();
        report("Loading matrices...");
        try {
            matrices = (await request()).matrices;
            loaded = true;
            render();
            report(matrices.length ? "" : "Create a named matrix to get started.");
        } catch (error) {
            report("Unable to load matrices. Go Back and reopen to retry. " + error.message, true);
        } finally {
            busy = false;
            syncControls();
        }
    });
    document.getElementById("matrix-back-button").addEventListener("click", showHome);
    select.addEventListener("change", () => {
        selectedId = select.value;
        render();
        report("");
    });
    document.getElementById("matrix-create-form").addEventListener("submit", event => {
        event.preventDefault();
        const value = name.value.trim();
        if (!value) return;
        perform(async () => {
            const matrix = await request("", "POST", {name: value});
            replaceMatrix(matrix);
            selectedId = matrix.id;
            name.value = "";
        }, "Matrix created.", false);
    });
    document.getElementById("matrix-rename").addEventListener("click", () => {
        const matrix = matrices.find(item => item.id === selectedId);
        const value = window.prompt("Rename matrix", matrix.name);
        if (value === null || !value.trim()) return;
        perform(async () => {
            replaceMatrix(await request("/" + matrix.id, "PATCH", {name: value.trim()}));
        }, "Matrix renamed.");
    });
    document.getElementById("matrix-delete").addEventListener("click", () => {
        const matrix = matrices.find(item => item.id === selectedId);
        if (!window.confirm("Delete " + matrix.name + " and all its tasks?")) return;
        perform(async () => {
            await request("/" + matrix.id, "DELETE");
            matrices = matrices.filter(item => item.id !== matrix.id);
            selectedId = null;
        }, "Matrix deleted.", false);
    });
})();
