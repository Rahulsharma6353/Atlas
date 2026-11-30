import {Bridge,h,clear} from "./core-settings.mjs";
export function coreModelStatus(snapshot) {
    return `${snapshot.core?.available ? "Core online" : "Core unavailable"} · ${snapshot.config.mode === "local_only" || snapshot.provider?.state === "disabled" ? "Local only" : snapshot.provider?.available ? "Model connected" : "Model unavailable"}`;
}
export function buildModelSettings() {
    const section = h("section", {}, h("h2", { text: "Atlas main system · Models" }));
    const status = h("p", { class: "hint", role: "status", "aria-live": "polite" });
    const mode = h("select", { id: "model-mode", "aria-label": "Reasoning mode" }, h("option", { value: "connected", text: "Connected model" }), h("option", { value: "local_only", text: "Local only" }));
    const provider = h("select", { id: "model-provider", "aria-label": "Provider" });
    for (const [id, label] of [["codex", "Codex account"], ["openai", "OpenAI"], ["anthropic", "Anthropic"], ["gemini", "Gemini"], ["compatible", "Compatible endpoint"]])
        provider.append(h("option", { value: id, text: label }));
    const model = h("input", { id: "model-name", type: "text", maxlength: 200, "aria-label": "Model name" });
    const endpoint = h("input", { id: "model-endpoint", type: "text", maxlength: 2048, "aria-label": "Compatible endpoint", placeholder: "https://…" });
    const key = h("input", { id: "model-key", type: "password", autocomplete: "off", spellcheck: "false", "aria-label": "Provider API key" });
    const feedback = h("p", { role: "status", "aria-live": "polite" });
    let saved = null, pending = false, edited = false, generation = 0;
    const save = h("button", { text: "Save model" }), test = h("button", { text: "Test saved connection" }), reload = h("button", { text: "Reload status (keep draft)" });
    const saveKey = h("button", { text: "Save key" }), clearKey = h("button", { text: "Remove key" });
    function availability() {
        mode.disabled = provider.disabled = model.disabled = pending;
        endpoint.disabled = pending || provider.value !== "compatible";
        key.disabled = saveKey.disabled = clearKey.disabled = pending || provider.value === "codex";
        save.disabled = test.disabled = pending || !saved;
        reload.disabled = pending;
        key.placeholder = saved?.config.provider === provider.value && saved.provider?.configured ? "•••••••• (stored)" : provider.value === "codex" ? "Uses the Atlas connected account" : "API key";
    }
    function accept(snapshot, fill) {
        if (saved && snapshot.config.revision < saved.config.revision) return;
        saved = snapshot;
        status.textContent = [coreModelStatus(snapshot), snapshot.provider?.message].filter(Boolean).join(' · ');
        if (fill) {
            mode.value = snapshot.config.mode;
            provider.value = snapshot.config.provider;
            model.value = snapshot.config.model;
            endpoint.value = snapshot.config.endpoint ?? "";
        }
        availability();
    }
    async function action(work, secret = false) {
        if (pending)
            return;
        generation++;
        pending = true;
        feedback.textContent = "";
        availability();
        try {
            await work();
        }
        catch (error) {
            feedback.textContent = secret ? "Provider key could not be saved. Retry when Atlas is available." : `${String(error)}. Your draft is preserved.`;
        }
        finally {
            pending = false;
            availability();
        }
    }
    provider.addEventListener("change", () => { key.value = ""; availability(); });
    for (const field of [mode, provider, model, endpoint])
        for (const event of ["input", "change"])
            field.addEventListener(event, () => { edited = true; });
    save.addEventListener("click", () => action(async () => {
        if (!/^[A-Za-z0-9][A-Za-z0-9._:/+\-]{0,199}$/.test(model.value))
            throw Error("Enter a valid model name");
        accept(await Bridge.modelConfigSave({ mode: mode.value, provider: provider.value, model: model.value, endpoint: provider.value === "compatible" ? endpoint.value : null, expected_revision: saved.config.revision }), false);
        feedback.textContent = "Model configuration saved.";
    }));
    test.addEventListener("click", () => action(async () => { const result = await Bridge.modelConnectionTest(); accept(result, false); feedback.textContent = result.ok ? "Saved connection verified." : result.config.mode === "local_only" ? "Local only. Core commands remain available." : "Saved model connection unavailable. Core commands remain available."; }));
    reload.addEventListener("click", () => action(async () => { accept(await Bridge.modelConfig(), !saved && !edited); }));
    async function writeKey(remove) {
        if (!remove && !key.value.trim())
            return;
        await action(async () => {
            try {
                await Bridge.modelKeySet(provider.value, remove ? null : key.value.trim());
            }
            finally {
                key.value = "";
            }
            accept(await Bridge.modelConfig(), false);
            feedback.textContent = remove ? "Provider key removed." : "Provider key saved in Atlas's protected store.";
        }, true);
    }
    saveKey.addEventListener("click", () => writeKey(false));
    clearKey.addEventListener("click", () => writeKey(true));
    for (const [label, field] of [["Reasoning", mode], ["Provider", provider], ["Model", model], ["Endpoint (compatible only)", endpoint]])
        section.append(h("div", { class: "row" }, h("label", { for: field.id, text: label }), field));
    section.append(status, h("div", { class: "row" }, h("label", { for: key.id, text: "API key" }), key, saveKey, clearKey), h("div", { class: "row" }, save, test, reload), feedback);
    status.textContent = "Model status loading…";
    mode.value = "connected";
    provider.value = "codex";
    availability();
    const initialGeneration = generation;
    void (async () => { try {
        const snapshot = await Bridge.modelConfig();
        if (generation === initialGeneration) accept(snapshot, !edited);
    }
    catch {
        if (generation === initialGeneration) status.textContent = "Core unavailable · Model status unavailable. Retry when Atlas is running.";
        availability();
    } })();
    return section;
}
