// Atlas Mission Control, Watch & Learn Workflow Studio, Durable Scheduler & Privacy Audit UI
// Modular ES module keeping index.html clean and maintainable.

function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k === 'text') node.textContent = v;
    else if (k === 'style') node.setAttribute('style', v);
    else if (k === 'hidden') node.hidden = !!v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
    else node.setAttribute(k, v === true ? '' : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    node.appendChild(typeof kid === 'string' ? document.createTextNode(kid) : kid);
  }
  return node;
}

function fmtAgo(epochSec) {
  if (!epochSec) return 'never';
  const diff = Math.max(0, Math.floor(Date.now() / 1000) - Number(epochSec));
  if (diff < 60) return 'just now';
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

export function createMissionControl({ mount, api, post, toast }) {
  const st = {
    tab: 'missions', // missions | workflows | scheduler | audit
    missions: [],
    briefing: null,
    workflows: [],
    recorder: { recording: false, steps: [] },
    jobs: [],
    audit: null,
    signals: [],
    newMissionOpen: false,
    newJobOpen: false,
    editingWorkflowId: '',
  };

  // Inject scoped CSS once
  if (!document.getElementById('atlas-mc-styles')) {
    const css = el('style', { id: 'atlas-mc-styles' });
    css.textContent = `
      .mc-shell{display:grid;gap:18px;margin-bottom:20px}
      .mc-banner{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;padding:20px 22px;border-radius:18px;background:linear-gradient(145deg,var(--nod-surface),var(--nod-side));border:1px solid var(--nod-border)}
      .mc-banner h2{font-size:23px;font-weight:700;letter-spacing:-.02em;margin:0;color:var(--text)}
      .mc-banner p{margin:4px 0 0;font-size:13.5px;color:var(--muted)}
      .mc-pills{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
      .mc-pill{font-size:12px;font-weight:600;padding:4px 11px;border-radius:999px;background:var(--bg);border:1px solid var(--nod-border);color:var(--muted)}
      .mc-pill.ok{color:#5ad8a6;border-color:rgba(90,216,166,.35);background:rgba(90,216,166,.08)}
      .mc-pill.warn{color:#f5b971;border-color:rgba(245,185,113,.35);background:rgba(245,185,113,.08)}
      .mc-pill.pink{color:#ffd0d9;border-color:rgba(255,145,172,.4);background:rgba(255,145,172,.12)}
      .mc-tabs{display:inline-flex;gap:4px;padding:4px;border-radius:999px;background:var(--nod-side);border:1px solid var(--nod-border-subtle);flex-wrap:wrap}
      .mc-tab{border:0;background:transparent;color:var(--muted);padding:7px 15px;border-radius:999px;font-size:13px;font-weight:600;cursor:pointer;transition:background .14s,color .14s}
      .mc-tab:hover{color:var(--text)}
      .mc-tab.on{background:var(--nod-accent-soft);color:#ffd0d9}
      :root[data-theme="light"] .mc-tab.on{color:var(--nod-accent)}
      .mc-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:16px}
      .mc-card{background:var(--nod-surface);border:1px solid var(--nod-border);border-radius:16px;padding:18px 20px;display:grid;gap:12px;align-content:start}
      .mc-card-hd{display:flex;align-items:flex-start;justify-content:space-between;gap:10px}
      .mc-card-hd h3{margin:0;font-size:16.5px;font-weight:650;color:var(--text)}
      .mc-target{font-size:13px;color:var(--muted);display:flex;align-items:center;justify-content:space-between;gap:8px}
      .mc-prog-track{height:8px;border-radius:999px;background:var(--bg);border:1px solid var(--nod-border-subtle);overflow:hidden}
      .mc-prog-fill{height:100%;border-radius:999px;background:linear-gradient(90deg,#ff91ac,#5ad8a6);transition:width .3s ease}
      .mc-act-list{display:grid;gap:6px;margin:0;padding:0;list-style:none}
      .mc-act-item{font-size:12.5px;color:var(--muted);display:flex;align-items:flex-start;gap:7px;line-height:1.45}
      .mc-act-dot{width:7px;height:7px;border-radius:50%;margin-top:5px;flex:none;background:var(--nod-pink)}
      .mc-act-dot.ok{background:#5ad8a6}
      .mc-next-box{padding:10px 12px;border-radius:12px;background:var(--bg);border:1px solid var(--nod-border-subtle);display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
      .mc-next-txt{font-size:12.5px;color:var(--text);flex:1;min-width:160px}
      .mc-ms-list{display:grid;gap:5px}
      .mc-ms-row{display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--text);cursor:pointer}
      .mc-ms-row.done span{text-decoration:line-through;color:var(--faint)}
      .mc-drawer{background:var(--nod-surface);border:1px solid var(--nod-pink);border-radius:16px;padding:18px 20px;display:grid;gap:12px}
      .mc-sig-bar{display:grid;gap:8px}
      .mc-sig{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 14px;border-radius:12px;background:rgba(255,145,172,.08);border:1px solid rgba(255,145,172,.28);font-size:13px}
      .mc-sig.critical{background:rgba(255,107,107,.1);border-color:rgba(255,107,107,.4)}
      .mc-step-row{display:grid;grid-template-columns:110px 1fr 1fr auto;gap:8px;align-items:center;padding:6px 0;border-bottom:1px solid var(--nod-border-subtle)}
      .mc-audit-tbl{width:100%;border-collapse:collapse;font-size:12.5px}
      .mc-audit-tbl th,.mc-audit-tbl td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--nod-border-subtle)}
      .mc-audit-tbl th{color:var(--faint);font-weight:600;text-transform:uppercase;font-size:11px;letter-spacing:.05em}
    `;
    document.head.appendChild(css);
  }

  async function refreshAll() {
    try {
      const [mRes, wRes, jRes, aRes, sRes] = await Promise.all([
        api('/api/missions'),
        api('/api/workflows'),
        api('/api/scheduler/jobs'),
        api('/api/permissions/audit?limit=40'),
        api('/api/presence/signals'),
      ]);
      st.missions = Array.isArray(mRes.missions) ? mRes.missions : [];
      st.briefing = mRes.briefing || null;
      st.workflows = Array.isArray(wRes.workflows) ? wRes.workflows : [];
      st.recorder = wRes.recorder || { recording: false, steps: [] };
      st.jobs = Array.isArray(jRes.jobs) ? jRes.jobs : [];
      st.audit = aRes || null;
      st.signals = Array.isArray(sRes.signals) ? sRes.signals : [];
      render();
      renderChatHeroStrip();
    } catch (e) {
      mount.replaceChildren(el('div', { class: 'card' }, el('p', { class: 'small muted', text: 'Could not load Mission Control: ' + e.message })));
    }
  }

  function renderChatHeroStrip() {
    const heroSlot = document.getElementById('nodHeroMissions');
    if (!heroSlot) return;
    const active = st.missions.filter(m => m.status === 'active' || m.status === 'blocked').slice(0, 2);
    if (!active.length) {
      heroSlot.hidden = true;
      heroSlot.replaceChildren();
      return;
    }
    heroSlot.hidden = false;
    heroSlot.replaceChildren(
      el('div', { style: 'width:100%;max-width:540px;margin-top:8px;text-align:left;display:grid;gap:8px' },
        el('div', { style: 'display:flex;align-items:center;justify-content:space-between;font-size:11.5px;font-weight:650;text-transform:uppercase;letter-spacing:.06em;color:var(--faint)' },
          el('span', { text: 'Active Missions' }),
          el('a', { href: '#tasks', style: 'color:var(--nod-pink);text-decoration:none', text: 'Mission Control →' })
        ),
        ...active.map(m => el('div', {
          style: 'padding:11px 14px;border-radius:13px;background:var(--nod-surface);border:1px solid var(--nod-border);display:grid;gap:6px;cursor:pointer',
          onClick: () => { location.hash = '#tasks'; }
        },
          el('div', { style: 'display:flex;justify-content:space-between;align-items:center;gap:8px' },
            el('strong', { style: 'font-size:13.5px;color:var(--text)', text: m.title }),
            el('span', { class: 'mc-pill ok', text: `${m.progress_pct}%` })
          ),
          el('div', { class: 'mc-prog-track' }, el('div', { class: 'mc-prog-fill', style: `width:${m.progress_pct}%` })),
          el('div', { class: 'small muted', style: 'font-size:12px', text: `Next: ${m.next_action || m.goal}` })
        ))
      )
    );
  }

  function buildNewMissionDrawer() {
    if (!st.newMissionOpen) return null;
    const titleIn = el('input', { class: 'in', placeholder: 'e.g. Grow SaaS Monthly Revenue', maxlength: 140 });
    const goalIn = el('input', { class: 'in', placeholder: 'Outcome description (e.g. Acquire 20 paying teams via outbound & content)', maxlength: 500 });
    const metricIn = el('input', { class: 'in', placeholder: 'Target metric (e.g. Monthly revenue)', value: 'Target completion' });
    const valIn = el('input', { class: 'in', type: 'number', step: 'any', value: '100' });
    const unitIn = el('input', { class: 'in', placeholder: 'Unit (%, USD, users)', value: '%' });
    const dlIn = el('input', { class: 'in', type: 'date' });
    const budgetIn = el('input', { class: 'in', type: 'number', step: '0.5', value: '10' });
    const msArea = el('textarea', { class: 'in', rows: 3, placeholder: 'Milestones (one per line):\nResearch 15 ideal customer prospects\nDraft personalized outreach templates\nReview conversion metrics' });
    const nextIn = el('input', { class: 'in', placeholder: 'First authorized step for Atlas to run…' });

    const saveBtn = el('button', { class: 'btn sm nod-pink', type: 'button', text: 'Launch Mission' });
    saveBtn.addEventListener('click', async () => {
      const title = titleIn.value.trim();
      if (!title) { toast('Enter a mission title first', true); return; }
      saveBtn.disabled = true;
      try {
        const milestones = msArea.value.split('\n').map(s => s.trim()).filter(Boolean);
        await post('/api/missions', {
          title,
          goal: goalIn.value.trim() || title,
          target_metric: metricIn.value.trim() || 'Target',
          target_value: Number(valIn.value || 100),
          unit: unitIn.value.trim() || '%',
          deadline: dlIn.value || '',
          budget_usd: Number(budgetIn.value || 10),
          milestones,
          next_action: nextIn.value.trim() || milestones[0] || `Research strategy for ${title}`,
        });
        st.newMissionOpen = false;
        toast('Mission created');
        await refreshAll();
      } catch (e) { toast(e.message, true); }
      saveBtn.disabled = false;
    });

    return el('div', { class: 'mc-drawer' },
      el('div', { style: 'display:flex;justify-content:space-between;align-items:center' },
        el('strong', { style: 'font-size:15px', text: 'Create Outcome-Based Mission' }),
        el('button', { class: 'btn sm', type: 'button', text: 'Cancel', onClick: () => { st.newMissionOpen = false; render(); } })
      ),
      el('div', { class: 'grid g2' },
        el('div', { class: 'field' }, el('label', { text: 'Mission Title' }), titleIn),
        el('div', { class: 'field' }, el('label', { text: 'Goal Summary' }), goalIn)
      ),
      el('div', { style: 'display:grid;grid-template-columns:2fr 1fr 1fr 1fr 1fr;gap:10px' },
        el('div', { class: 'field' }, el('label', { text: 'Target Metric' }), metricIn),
        el('div', { class: 'field' }, el('label', { text: 'Target Value' }), valIn),
        el('div', { class: 'field' }, el('label', { text: 'Unit' }), unitIn),
        el('div', { class: 'field' }, el('label', { text: 'Deadline' }), dlIn),
        el('div', { class: 'field' }, el('label', { text: 'Budget ($)' }), budgetIn)
      ),
      el('div', { class: 'field' }, el('label', { text: 'Milestones (one per line)' }), msArea),
      el('div', { class: 'field' }, el('label', { text: 'Immediate Next Action' }), nextIn),
      el('div', { style: 'display:flex;justify-content:flex-end;gap:8px' }, saveBtn)
    );
  }

  function renderMissionsTab() {
    const cards = st.missions.map(m => {
      const runBtn = el('button', { class: 'btn sm nod-pink', type: 'button', text: '▶ Run Next Step' });
      runBtn.addEventListener('click', async () => {
        runBtn.disabled = true;
        runBtn.textContent = 'Running…';
        try {
          const out = await post(`/api/missions/${encodeURIComponent(m.id)}/advance`, {}, 60000);
          const r = out.result || {};
          if (r.ok && r.verified) toast(`Verified step completed (${m.title})`);
          else if (out.draft) toast('Queued outbound draft for your approval');
          else toast(r.error || 'Step did not verify', true);
          await refreshAll();
        } catch (e) { toast(e.message, true); }
        runBtn.disabled = false;
        runBtn.textContent = '▶ Run Next Step';
      });

      const pauseBtn = el('button', {
        class: 'btn sm',
        type: 'button',
        text: m.status === 'paused' ? 'Resume' : 'Pause',
        onClick: async () => {
          await post(`/api/missions/${encodeURIComponent(m.id)}`, { status: m.status === 'paused' ? 'active' : 'paused' });
          await refreshAll();
        }
      });

      const delBtn = el('button', {
        class: 'btn sm',
        type: 'button',
        style: 'color:var(--bad)',
        text: 'Delete',
        onClick: async () => {
          await post(`/api/missions/${encodeURIComponent(m.id)}/delete`, {});
          toast('Mission removed');
          await refreshAll();
        }
      });

      const statusCls = m.status === 'active' ? 'ok' : (m.status === 'blocked' ? 'warn' : '');
      const acts = Array.isArray(m.latest_activity) ? m.latest_activity.slice(0, 4) : [];
      const milestones = Array.isArray(m.milestones) ? m.milestones : [];

      return el('article', { class: 'mc-card' },
        el('div', { class: 'mc-card-hd' },
          el('div', {},
            el('h3', { text: m.title }),
            el('div', { class: 'small muted', style: 'margin-top:2px', text: m.goal })
          ),
          el('div', { style: 'display:flex;gap:6px;align-items:center' },
            m.pending_approvals > 0 ? el('span', { class: 'mc-pill warn', text: `${m.pending_approvals} awaiting approval` }) : null,
            el('span', { class: `mc-pill ${statusCls}`, text: `${m.status.toUpperCase()} · ${m.progress_pct}%` })
          )
        ),
        el('div', { class: 'mc-target' },
          el('span', { text: `Target: ${m.target_metric} (${m.target_value} ${m.unit})` }),
          el('span', { text: `Agents: ${(m.assigned_agents || ['atlas']).join(', ')}${m.deadline ? ' · Due ' + m.deadline : ''} · Budget $${Number(m.spent_usd || 0).toFixed(2)}/$${Number(m.budget_usd || 0).toFixed(0)}` })
        ),
        el('div', { class: 'mc-prog-track' }, el('div', { class: 'mc-prog-fill', style: `width:${m.progress_pct}%` })),
        milestones.length ? el('div', { class: 'mc-ms-list' },
          ...milestones.map(ms => {
            const chk = el('input', { type: 'checkbox' });
            chk.checked = !!ms.done;
            chk.addEventListener('change', async () => {
              await post(`/api/missions/${encodeURIComponent(m.id)}/milestone`, { milestone_id: ms.id, done: chk.checked });
              await refreshAll();
            });
            return el('label', { class: 'mc-ms-row' + (ms.done ? ' done' : '') }, chk, el('span', { text: ms.title }));
          })
        ) : null,
        acts.length ? el('div', {},
          el('div', { class: 'small muted', style: 'font-weight:600;margin-bottom:4px', text: 'Latest Verified Activity' }),
          el('ul', { class: 'mc-act-list' },
            ...acts.map(a => el('li', { class: 'mc-act-item' },
              el('i', { class: 'mc-act-dot' + (a.verified ? ' ok' : '') }),
              el('span', { text: `${a.summary} (${fmtAgo(a.created_at)})` })
            ))
          )
        ) : null,
        el('div', { class: 'mc-next-box' },
          el('div', { class: 'mc-next-txt' },
            el('strong', { style: 'font-size:11.5px;text-transform:uppercase;color:var(--faint);display:block', text: 'Next Authorized Action' }),
            el('span', { text: m.next_action || 'All steps complete' })
          ),
          el('div', { style: 'display:flex;gap:6px;align-items:center' }, runBtn, pauseBtn, delBtn)
        )
      );
    });

    return el('div', { style: 'display:grid;gap:14px' },
      buildNewMissionDrawer(),
      cards.length
        ? el('div', { class: 'mc-grid' }, ...cards)
        : el('div', { class: 'nod-empty' },
            el('b', { text: 'No active missions yet' }),
            el('span', { class: 'small muted', text: 'Give Atlas a long-term goal with measurable milestones, approved tools, and verified outcomes.' }),
            el('button', { class: 'btn nod-pink', type: 'button', text: '+ Create First Mission', onClick: () => { st.newMissionOpen = true; render(); } })
          )
    );
  }

  function renderWorkflowsTab() {
    const recOn = !!st.recorder.recording;
    const wfNameIn = el('input', { class: 'in', placeholder: 'Workflow name (e.g. Export Weekly Analytics CSV)', style: 'min-width:260px;flex:1' });

    const recBtn = el('button', {
      class: 'btn ' + (recOn ? '' : 'nod-pink'),
      type: 'button',
      text: recOn ? '■ Stop & Save Demonstration' : '● Record Watch & Learn Demo',
      onClick: async () => {
        try {
          if (!recOn) {
            await post('/api/workflows/record/start', {});
            toast('Recording desktop demonstration — perform your task now');
          } else {
            const nm = wfNameIn.value.trim() || `Recorded Workflow ${new Date().toLocaleTimeString()}`;
            await post('/api/workflows/record/stop', { name: nm });
            toast('Saved reusable Watch & Learn workflow: ' + nm);
          }
          await refreshAll();
        } catch (e) { toast(e.message, true); }
      }
    });

    const manualAddBtn = el('button', {
      class: 'btn sm',
      type: 'button',
      text: '+ New Editable Workflow',
      onClick: async () => {
        const nm = wfNameIn.value.trim() || 'Custom Desktop Workflow';
        try {
          const r = await post('/api/workflows/save', {
            name: nm,
            steps: [{ action: 'wait', seconds: 0.5 }],
          });
          st.editingWorkflowId = r.workflow.id;
          toast('Created editable workflow');
          await refreshAll();
        } catch (e) { toast(e.message, true); }
      }
    });

    const wfCards = st.workflows.map(wf => {
      const isEditing = st.editingWorkflowId === wf.id;
      const steps = Array.isArray(wf.steps) ? wf.steps : [];

      const replayBtn = el('button', { class: 'btn sm nod-pink', type: 'button', text: '▶ Replay & Verify' });
      replayBtn.addEventListener('click', async () => {
        replayBtn.disabled = true;
        replayBtn.textContent = 'Replaying…';
        try {
          const res = await post('/api/workflows/replay', { id: wf.id, approved: true }, 60000);
          if (res.ok && res.verified) {
            toast(`Verified workflow '${wf.name}' (${res.steps_completed}/${res.steps_total} steps)`);
          } else {
            toast(`Workflow ${res.status}: ${res.steps_completed}/${res.steps_total} steps — ${res.error || 'failed'}`, true);
          }
          await refreshAll();
        } catch (e) { toast(e.message, true); }
        replayBtn.disabled = false;
        replayBtn.textContent = '▶ Replay & Verify';
      });

      const editBtn = el('button', {
        class: 'btn sm',
        type: 'button',
        text: isEditing ? 'Close Editor' : `Edit Steps (${steps.length})`,
        onClick: () => { st.editingWorkflowId = isEditing ? '' : wf.id; render(); }
      });

      const delBtn = el('button', {
        class: 'btn sm',
        type: 'button',
        style: 'color:var(--bad)',
        text: 'Delete',
        onClick: async () => {
          await post('/api/workflows/delete', { id: wf.id });
          toast('Workflow deleted');
          await refreshAll();
        }
      });

      let editorBox = null;
      if (isEditing) {
        const draftSteps = steps.map(s => ({ ...s }));
        const rowsWrap = el('div', { style: 'display:grid;gap:6px' });
        const rebuildRows = () => {
          rowsWrap.replaceChildren(...draftSteps.map((stepObj, idx) => {
            const actSel = el('select', { class: 'in', style: 'height:32px;font-size:12px' },
              ...['click_text', 'type', 'hotkey', 'press', 'open_url', 'launch_app', 'wait', 'scroll'].map(a => el('option', { value: a, text: a }))
            );
            actSel.value = stepObj.action || 'wait';
            actSel.addEventListener('change', () => { stepObj.action = actSel.value; });

            const tgtIn = el('input', {
              class: 'in',
              style: 'height:32px;font-size:12px',
              placeholder: 'Target / URL / App / Keys',
              value: stepObj.target || stepObj.url || stepObj.app || (Array.isArray(stepObj.keys) ? stepObj.keys.join('+') : stepObj.key || '')
            });
            tgtIn.addEventListener('input', () => {
              const v = tgtIn.value.trim();
              if (stepObj.action === 'open_url') stepObj.url = v;
              else if (stepObj.action === 'launch_app') stepObj.app = v;
              else if (stepObj.action === 'hotkey') stepObj.keys = v.split('+').map(x => x.trim()).filter(Boolean);
              else if (stepObj.action === 'press') stepObj.key = v;
              else stepObj.target = v;
            });

            const valIn = el('input', {
              class: 'in',
              style: 'height:32px;font-size:12px',
              placeholder: 'Text / Seconds',
              value: stepObj.text !== undefined ? stepObj.text : (stepObj.seconds !== undefined ? String(stepObj.seconds) : '')
            });
            valIn.addEventListener('input', () => {
              if (stepObj.action === 'wait') stepObj.seconds = Number(valIn.value || 0.5);
              else stepObj.text = valIn.value;
            });

            const rmBtn = el('button', {
              class: 'btn sm',
              type: 'button',
              text: '×',
              onClick: () => { if (draftSteps.length > 1) { draftSteps.splice(idx, 1); rebuildRows(); } }
            });
            return el('div', { class: 'mc-step-row' }, actSel, tgtIn, valIn, rmBtn);
          }));
        };
        rebuildRows();

        const addStepBtn = el('button', {
          class: 'btn sm',
          type: 'button',
          text: '+ Add Step',
          onClick: () => { draftSteps.push({ action: 'wait', seconds: 0.5 }); rebuildRows(); }
        });
        const saveWfBtn = el('button', {
          class: 'btn sm nod-pink',
          type: 'button',
          text: 'Save Workflow Steps',
          onClick: async () => {
            try {
              await post('/api/workflows/update', { id: wf.id, steps: draftSteps });
              st.editingWorkflowId = '';
              toast('Saved workflow steps');
              await refreshAll();
            } catch (e) { toast(e.message, true); }
          }
        });
        editorBox = el('div', { style: 'padding:12px;border-radius:12px;background:var(--bg);border:1px solid var(--nod-border-subtle);display:grid;gap:10px' },
          rowsWrap,
          el('div', { style: 'display:flex;justify-content:space-between' }, addStepBtn, saveWfBtn)
        );
      }

      return el('div', { class: 'mc-card' },
        el('div', { class: 'mc-card-hd' },
          el('div', {},
            el('h3', { text: wf.name }),
            el('div', { class: 'small muted', text: `${steps.length} step(s) · Reusable Watch & Learn procedure` })
          ),
          el('div', { style: 'display:flex;gap:6px' }, replayBtn, editBtn, delBtn)
        ),
        editorBox
      );
    });

    return el('div', { style: 'display:grid;gap:14px' },
      el('div', { class: 'mc-card' },
        el('div', { style: 'display:flex;align-items:center;gap:10px;flex-wrap:wrap' }, wfNameIn, recBtn, manualAddBtn),
        el('p', { class: 'small muted', style: 'margin:0', text: 'Demonstrate any task once on your desktop, edit the captured steps cleanly, and replay with verified step-by-step completion.' })
      ),
      wfCards.length ? el('div', { class: 'mc-grid' }, ...wfCards) : el('div', { class: 'nod-empty' }, el('b', { text: 'No Watch & Learn workflows recorded yet' }))
    );
  }

  function renderSchedulerTab() {
    const nameIn = el('input', { class: 'in', placeholder: 'Job name (e.g. Competitor Pricing Check)' });
    const trigSel = el('select', { class: 'in' },
      el('option', { value: 'interval', text: 'Interval (minutes)' }),
      el('option', { value: 'daily', text: 'Daily at HH:MM' }),
      el('option', { value: 'webhook', text: 'Webhook trigger' })
    );
    const schedIn = el('input', { class: 'in', placeholder: '60 (minutes) or 09:00', value: '60' });
    const promptIn = el('input', { class: 'in', placeholder: 'Authorized prompt for Atlas to execute & verify…' });
    const addJobBtn = el('button', {
      class: 'btn sm nod-pink',
      type: 'button',
      text: '+ Save Durable Job',
      onClick: async () => {
        if (!nameIn.value.trim() || !promptIn.value.trim()) { toast('Enter job name and prompt', true); return; }
        const trig = trigSel.value;
        const mins = trig === 'interval' ? Math.max(1, parseInt(schedIn.value, 10) || 60) : 1440;
        await post('/api/scheduler/jobs', {
          name: nameIn.value.trim(),
          trigger: trig,
          interval_minutes: mins,
          schedule: trig === 'daily' ? (schedIn.value.trim() || '09:00') : `Every ${mins}m`,
          prompt: promptIn.value.trim(),
          max_retries: 2,
          deadline_sec: 90,
        });
        toast('Saved to SQLite Durable Scheduler');
        await refreshAll();
      }
    });

    const jobCards = st.jobs.map(j => {
      const lastRun = (j.runs && j.runs[0]) || null;
      return el('div', { class: 'mc-card' },
        el('div', { class: 'mc-card-hd' },
          el('div', {},
            el('h3', { text: j.name }),
            el('div', { class: 'small muted', text: `${j.trigger.toUpperCase()} · ${j.schedule} · Retries ${j.retry_count || 0}/${j.max_retries || 2} · Deadline ${j.deadline_sec || 90}s` })
          ),
          el('span', { class: 'mc-pill ' + (j.last_status === 'completed' ? 'ok' : (j.last_status === 'failed' ? 'warn' : '')), text: `${j.enabled ? 'ENABLED' : 'PAUSED'} · ${j.last_status || 'idle'}` })
        ),
        el('div', { class: 'small muted', text: `Prompt: ${j.prompt}` }),
        lastRun ? el('div', { class: 'small', style: 'padding:8px 10px;border-radius:10px;background:var(--bg)', text: `Last run (${fmtAgo(lastRun.at)}): [${lastRun.status}${lastRun.verified ? ' · ✓ verified' : ''}] ${(lastRun.output || '').slice(0, 160)}` }) : null,
        el('div', { style: 'display:flex;gap:8px;justify-content:flex-end' },
          el('button', {
            class: 'btn sm nod-pink',
            type: 'button',
            text: '▶ Run Now',
            onClick: async () => {
              const out = await post('/api/scheduler/jobs/run', { id: j.id }, 60000);
              const r = out.result || {};
              toast(r.ok ? `Verified: ${j.name}` : `Failed: ${r.error || 'unverified'}`, !r.ok);
              await refreshAll();
            }
          }),
          el('button', {
            class: 'btn sm',
            type: 'button',
            text: j.enabled ? 'Pause' : 'Enable',
            onClick: async () => { await post('/api/scheduler/jobs/toggle', { id: j.id }); await refreshAll(); }
          }),
          el('button', {
            class: 'btn sm',
            type: 'button',
            style: 'color:var(--bad)',
            text: 'Delete',
            onClick: async () => { await post('/api/scheduler/jobs/delete', { id: j.id }); await refreshAll(); }
          })
        )
      );
    });

    return el('div', { style: 'display:grid;gap:14px' },
      el('div', { class: 'mc-card' },
        el('strong', { style: 'font-size:14.5px', text: 'SQLite Durable Job Scheduler (Crash Recovery · Slot Dedup · Retries · Deadlines)' }),
        el('div', { style: 'display:grid;grid-template-columns:1.3fr 1fr .8fr 2fr auto;gap:8px;align-items:center' }, nameIn, trigSel, schedIn, promptIn, addJobBtn)
      ),
      el('div', { class: 'mc-grid' }, ...jobCards)
    );
  }

  function renderAuditTab() {
    const a = st.audit || {};
    const priv = a.privacy || { privacy_mode: 'hybrid', cloud_screen_sharing_enabled: false };
    const cost = a.cost_summary || {};
    const logs = Array.isArray(a.audit_log) ? a.audit_log : [];

    const modeCard = (id, title, desc) => {
      const active = priv.privacy_mode === id;
      const b = el('button', {
        class: 'theme-card',
        type: 'button',
        'aria-checked': active ? 'true' : 'false',
        onClick: async () => {
          await post('/api/permissions/privacy', { privacy_mode: id });
          toast(`Privacy mode switched to ${title}`);
          await refreshAll();
        }
      },
        el('strong', { style: 'font-size:13.5px;color:var(--text)', text: title + (active ? ' ✓' : '') }),
        el('span', { class: 'small muted', style: 'font-weight:400;line-height:1.35', text: desc })
      );
      return b;
    };

    return el('div', { style: 'display:grid;gap:14px' },
      el('div', { class: 'mc-card' },
        el('div', { class: 'mc-card-hd' },
          el('div', {},
            el('h3', { text: 'Data Ownership & Privacy Mode' }),
            el('div', { class: 'small muted', text: 'Explicitly control whether models and screenshots stay strictly on this PC or may use connected cloud APIs.' })
          ),
          el('div', { style: 'display:flex;gap:8px;flex-wrap:wrap' },
            el('span', { class: 'mc-pill ok', text: `${cost.local_calls || 0}/${cost.calls || 0} Local Calls` }),
            el('span', { class: 'mc-pill', text: `${cost.total_tokens || 0} Est. Tokens · $${Number(cost.total_cost_usd || 0).toFixed(4)}` })
          )
        ),
        el('div', { style: 'display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px' },
          modeCard('local_only', 'Local-Only (100% On-Device)', 'Strictly blocks all cloud APIs and cloud screenshots. Uses local Ollama + Whisper + Vault only.'),
          modeCard('hybrid', 'Hybrid (Screenshots Local)', 'Vault & screenshots stay local by default; allows text reasoning on signed-in cloud models.'),
          modeCard('cloud_enabled', 'Cloud-Enabled (Multimodal)', 'Allows cloud reasoning and multimodal screenshot analysis when requested.')
        )
      ),
      el('div', { class: 'mc-card' },
        el('h3', { text: 'Centralized Action & Permission Audit Log' }),
        logs.length ? el('table', { class: 'mc-audit-tbl' },
          el('thead', {}, el('tr', {},
            el('th', { text: 'Time' }), el('th', { text: 'Actor' }), el('th', { text: 'Category' }),
            el('th', { text: 'Action / Target' }), el('th', { text: 'Decision' }), el('th', { text: 'Reason' })
          )),
          el('tbody', {}, ...logs.slice(0, 25).map(l => el('tr', {},
            el('td', { text: fmtAgo(l.created_at) }),
            el('td', { text: l.actor }),
            el('td', { text: l.category }),
            el('td', { text: `${l.action}${l.target ? ' → ' + l.target.slice(0, 48) : ''}` }),
            el('td', {}, el('span', { class: 'mc-pill ' + (l.decision === 'allowed' ? 'ok' : 'warn'), text: l.decision })),
            el('td', { class: 'small muted', text: l.reason })
          )))
        ) : el('div', { class: 'small muted', text: 'No audited actions recorded yet.' })
      )
    );
  }

  function render() {
    const b = st.briefing || { headline: "Here's what we're working towards.", counts: {} };
    const counts = b.counts || {};
    const privMode = (st.audit && st.audit.privacy && st.audit.privacy.privacy_mode) || 'hybrid';

    const nightBtn = el('button', {
      class: 'btn sm',
      type: 'button',
      text: '☾ Run Night Shift',
      onClick: async () => {
        nightBtn.disabled = true;
        nightBtn.textContent = '☾ Researching…';
        try {
          const r = await post('/api/missions/night-shift', {}, 60000);
          toast(`Night Shift complete: researched ${(r.researched || []).length} mission(s)`);
          await refreshAll();
        } catch (e) { toast(e.message, true); }
        nightBtn.disabled = false;
        nightBtn.textContent = '☾ Run Night Shift';
      }
    });

    const newMsnBtn = el('button', {
      class: 'btn sm nod-pink',
      type: 'button',
      text: '+ New Mission',
      onClick: () => { st.tab = 'missions'; st.newMissionOpen = true; render(); }
    });

    const banner = el('div', { class: 'mc-banner' },
      el('div', {},
        el('h2', { text: b.headline || "Here's what we're working towards." }),
        el('p', { text: 'Atlas Missions · Watch & Learn · Portable Personal Memory — your computer, your models, your intelligence.' }),
        el('div', { class: 'mc-pills' },
          el('span', { class: 'mc-pill ok', text: `${counts.active || 0} Active Missions` }),
          counts.pending_approvals ? el('span', { class: 'mc-pill warn', text: `${counts.pending_approvals} Drafts Awaiting Approval` }) : null,
          el('span', { class: 'mc-pill pink', text: `Privacy: ${privMode.replace('_', '-')}` }),
          el('span', { class: 'mc-pill', text: `${st.workflows.length} Watch & Learn Workflows` })
        )
      ),
      el('div', { style: 'display:flex;gap:8px;align-items:center;flex-wrap:wrap' }, nightBtn, newMsnBtn)
    );

    const sigBar = st.signals.length ? el('div', { class: 'mc-sig-bar' },
      ...st.signals.slice(0, 3).map(sig => el('div', { class: 'mc-sig ' + (sig.priority === 'critical' ? 'critical' : '') },
        el('div', {},
          el('strong', { text: sig.title + ' — ' }),
          el('span', { class: 'muted', text: sig.detail })
        ),
        el('button', {
          class: 'btn sm',
          type: 'button',
          text: 'Dismiss',
          onClick: async () => { await post('/api/presence/dismiss', { id: sig.id }); await refreshAll(); }
        })
      ))
    ) : null;

    const tabs = el('div', { class: 'mc-tabs', role: 'tablist' },
      ...[
        ['missions', `Mission Control (${st.missions.length})`],
        ['workflows', `Watch & Learn (${st.workflows.length})`],
        ['scheduler', `Durable Jobs (${st.jobs.length})`],
        ['audit', 'Privacy & Action Audit'],
      ].map(([id, label]) => el('button', {
        class: 'mc-tab' + (st.tab === id ? ' on' : ''),
        type: 'button',
        text: label,
        onClick: () => { st.tab = id; render(); }
      }))
    );

    const body = st.tab === 'missions'
      ? renderMissionsTab()
      : st.tab === 'workflows'
        ? renderWorkflowsTab()
        : st.tab === 'scheduler'
          ? renderSchedulerTab()
          : renderAuditTab();

    mount.replaceChildren(el('div', { class: 'mc-shell' }, banner, sigBar, tabs, body));
  }

  return { refresh: refreshAll, setTab: t => { st.tab = t; render(); } };
}
