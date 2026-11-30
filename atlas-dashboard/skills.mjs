import {Bridge,h,clear} from "./core-settings.mjs";
const actions = new Set(["open", "click", "semantic_click", "fill", "press", "read", "select", "check", "wait", "back", "desktop_click", "desktop_fill", "desktop_press", "desktop_verify_text", "verify_text", "launch_app"]);
const blank = { name: "", description: "", trigger: "", parameters: {}, steps: [{ action: "verify_text", target: "" }], checks: [0] };
function definition(skill) { return { name: skill.name, description: skill.description, trigger: skill.trigger, parameters: skill.parameters, steps: skill.steps, checks: skill.checks }; }
export function parseSkillDraft(raw) {
    const value = JSON.parse(raw);
    if (!value || Array.isArray(value) || Object.keys(value).sort().join() !== "checks,description,name,parameters,steps,trigger")
        throw Error("Supply name, description, trigger, parameters, steps and checks only");
    for (const [field, limit] of [["name", 80], ["description", 2000], ["trigger", 200]])
        if (typeof value[field] !== "string" || value[field].length > limit || field !== "description" && !value[field].trim())
            throw Error(`Invalid ${field}`);
    if (!value.parameters || Array.isArray(value.parameters) || typeof value.parameters !== "object")
        throw Error("Parameters must be a bounded schema object");
    if (!Array.isArray(value.steps) || value.steps.length < 1 || value.steps.length > 8)
        throw Error("Give 1 to 8 supported steps");
    for (const step of value.steps)
        if (!step || !actions.has(step.action) || Object.keys(step).some(k => !["action", "target", "value", "app"].includes(k)) || Object.values(step).some(v => typeof v !== "string"))
            throw Error("Unsupported skill action/fields");
    if (!Array.isArray(value.checks) || value.checks.some((i) => !Number.isInteger(i) || typeof i !== "number" || i < 0 || i >= value.steps.length || !["verify_text", "desktop_verify_text"].includes(value.steps[i].action)) || new Set(value.checks).size !== value.checks.length)
        throw Error("Checks must identify unique explicit verification steps");
    return value;
}
export function buildSkillSettings(initialAgent) {
    const section = h("section", { class: "skill-settings" }, h("h2", { text: "Agent Skills" })), body = h("div"), progress = h("div");
    section.append(body, progress);
    let syncProgress = () => { };
    const owners = new Map();
    let agent = initialAgent, epoch = 0, timer;
    function owned(id = agent) { let state = owners.get(id); if (!state) {
        state = { skills: [], selected: "", drafts: new Map(), parameters: new Map(), task: null, pending: false, loaded: false, error: "", loadGeneration: 0 };
        owners.set(id, state);
    } return state; }
    async function refresh(owner, token, redraw = true) {
        const state = owned(owner), generation = ++state.loadGeneration;
        try {
            const result = await Bridge.agentSkills(owner);
            if (generation !== state.loadGeneration)
                return;
            if (result.bot_id !== owner)
                throw Error("Wrong skill owner");
            state.skills = result.skills.filter(s => s.owner === owner).map(s => { const existing = state.skills.find(old => old.id === s.id); return existing && existing.revision > s.revision ? existing : s; });
            state.loaded = true;
            if (!state.selected && !state.drafts.has("new"))
                state.selected = state.skills[0]?.id ?? "";
            state.error = "";
        }
        catch (error) {
            if (generation !== state.loadGeneration)
                return;
            state.error = `Skills unavailable: ${String(error)}. Your drafts are preserved.`;
        }
        if (agent === owner && epoch === token) {
            if (redraw)
                draw();
            else
                syncProgress();
        }
    }
    async function poll(owner, token) {
        const state = owned(owner);
        try {
            state.task = await Bridge.skillTask(owner);
            state.error = "";
        }
        catch (error) {
            state.error = `Progress unavailable: ${String(error)}`;
        }
        if (state.task && ["completed", "failed", "stopped"].includes(state.task.state))
            await refresh(owner, token, false);
        if (agent !== owner || epoch !== token)
            return;
        syncProgress();
        if (state.task && !["completed", "failed", "stopped"].includes(state.task.state))
            timer = setTimeout(() => void poll(owner, token), 1500);
    }
    function draw() {
        clear(body);
        clear(progress);
        if (!agent) {
            syncProgress = () => { };
            body.append(h("p", { text: "Select or create an agent to teach skills." }));
            return;
        }
        const owner = agent, state = owned(), token = epoch, key = state.selected || "new";
        let skill = state.skills.find(s => s.id === state.selected);
        const picker = h("select", { "aria-label": "Skill", id: "skill-picker" }, h("option", { value: "", text: "New draft" }));
        for (const s of state.skills)
            picker.append(h("option", { value: s.id, text: `${s.name} · ${s.status}${s.enabled ? " · enabled" : " · disabled"} · r${s.revision}` }));
        picker.value = state.selected;
        const raw = state.drafts.get(key) ?? JSON.stringify(skill ? definition(skill) : blank, null, 2);
        if (state.loaded || state.selected)
            state.drafts.set(key, raw);
        const editor = h("textarea", { id: "skill-definition", "aria-label": "Skill definition JSON", rows: 12, spellcheck: "false" });
        editor.value = raw;
        editor.addEventListener("input", () => state.drafts.set(key, editor.value));
        const parameters = h("textarea", { id: "skill-parameters", "aria-label": "Run parameter values JSON", rows: 2, spellcheck: "false" });
        parameters.value = state.parameters.get(key) ?? "{}";
        parameters.addEventListener("input", () => state.parameters.set(key, parameters.value));
        const notice = h("p", { role: "status", "aria-live": "polite", text: state.error });
        async function action(work) { if (state.pending)
            return; state.pending = true; state.error = ""; draw(); try {
            await work();
        }
        catch (error) {
            state.error = `${String(error)}. Your draft is preserved.`;
        }
        finally {
            state.pending = false;
            if (agent === owner && epoch === token)
                draw();
        } }
        const save = h("button", { text: "Save draft", onclick: () => action(async () => { const value = parseSkillDraft(state.drafts.get(key)); const result = skill ? await Bridge.skillUpdate(owner, skill.id, { ...value, expected_revision: skill.revision }) : await Bridge.skillCreate(owner, value); if (result.owner !== owner)
                throw Error("Wrong skill owner"); state.selected = result.id; state.skills = state.skills.filter(s => s.id !== result.id).concat(result); state.drafts.delete(key); }) });
        async function run(test) { await action(async () => { if (!skill)
            throw Error("Save the draft first"); const values = JSON.parse(state.parameters.get(key) ?? "{}"); if (!values || typeof values !== "object" || Array.isArray(values))
            throw Error("Run parameters must be an object"); if (state.drafts.get(key) !== JSON.stringify(definition(skill), null, 2))
            throw Error("Save changed draft before testing or running"); state.task = await Bridge.skillRun(owner, skill.id, { parameters: values, expected_revision: skill.revision }, test); }); if (state.task && agent === owner && epoch === token)
            await poll(owner, token); }
        const test = h("button", { text: "Test saved draft", onclick: () => run(true) }), runBtn = h("button", { text: "Run enabled skill", onclick: () => run(false) });
        const enable = h("button", { text: skill?.enabled ? "Disable" : "Enable", onclick: () => action(async () => { if (!skill)
                return; const result = await Bridge.skillSetEnabled(owner, skill.id, !skill.enabled, skill.revision); state.skills = state.skills.map(s => s.id === result.id ? result : s); }) });
        const newBtn = h("button", { text: "New skill", onclick: () => { state.selected = ""; draw(); } }), reload = h("button", { text: "Refresh skills (keep draft)", onclick: () => refresh(owner, token) });
        picker.addEventListener("change", () => { state.selected = picker.value; draw(); });
        body.append(h("p", { class: "hint", text: `Owner: ${owner} · Draft → Test → Fix → Enable. Tests use this agent's conversation and current tool permissions. Checks must actually pass before activation.` }), picker, newBtn, reload, h("label", { for: editor.id, text: "Declarative definition (JSON)" }), editor, h("p", { class: "hint", text: "Supported actions only, 1–8 steps. checks are zero-based verify_text/desktop_verify_text indexes. Parameters: bounded string or enum schemas; whole-field ${name} substitution only." }), h("label", { for: parameters.id, text: "Test / run parameter values (JSON)" }), parameters, h("div", { class: "row" }, save, test, runBtn, enable), notice);
        syncProgress = () => {
            skill = state.skills.find(s => s.id === state.selected);
            notice.textContent = state.error;
            clear(progress);
            clear(picker);
            picker.append(h("option", { value: "", text: "New draft" }));
            for (const s of state.skills)
                picker.append(h("option", { value: s.id, text: `${s.name} · ${s.status}${s.enabled ? " · enabled" : " · disabled"} · r${s.revision}` }));
            picker.value = state.selected;
            if (state.task) {
                const task = state.task;
                const pendingStep = task.task?.steps?.find(step => step.state === 'awaiting_approval');
                const approval = task.state === 'awaiting_approval' ? pendingStep ? `Allow ${pendingStep.action} on ${pendingStep.target || 'the pending target'}?` : 'A pending action requires approval. Inspect the current task before approving.' : '';
                progress.append(h("p", { role: "status", text: [`Task: ${task.state}`, task.skill ? `Tested revision ${task.skill.revision}` : "", task.answer, task.error, approval, ...(task.skill_progress ?? []).map(p => `Step ${p.index + 1}: ${p.action} · ${p.state} · ${p.verification ?? ""} ${p.result ?? ""}`), task.skill_result ? JSON.stringify(task.skill_result) : ""].filter(Boolean).join("\n") }));
                const active = !["completed", "failed", "stopped"].includes(task.state);
                for (const [actionName, label] of [["approve", "Approve pending action"], ["stop", "Stop task"]]) {
                    const control = h("button", { text: label, onclick: () => action(async () => { state.task = await Bridge.skillTaskControl(owner, actionName); await poll(owner, token); }) });
                    control.disabled = state.pending || !active || actionName === "approve" && task.state !== "awaiting_approval";
                    progress.append(control);
                }
            }
            for (const control of body.querySelectorAll("input, textarea, button, select"))
                if (state.pending)
                    control.disabled = true;
            const retainedActive = state.task && !['completed', 'failed', 'stopped', 'cancelled'].includes(state.task.state);
            test.disabled = state.pending || retainedActive || !skill;
            runBtn.disabled = state.pending || retainedActive || !skill || skill.status !== "verified" || !skill.enabled;
            enable.disabled = state.pending || !skill || (!skill.enabled && skill.status !== "verified");
            enable.textContent = skill?.enabled ? "Disable" : "Enable";
        };
        syncProgress();
    }
    section.addEventListener("selected-agent", event => { const next = event.detail; if (next === agent)
        return; agent = next; epoch++; if (timer)
        clearTimeout(timer); draw(); if (agent) {
        void refresh(agent, epoch);
        if (owned().task)
            void poll(agent, epoch);
    } });
    draw();
    if (agent)
        void refresh(agent, epoch);
    return section;
}
