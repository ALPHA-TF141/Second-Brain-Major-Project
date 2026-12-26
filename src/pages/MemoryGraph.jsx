import { useCallback, useEffect, useState } from 'react';
import { Check, ChevronDown, ChevronRight, Loader2, Pencil, Pin, Search, Trash2, X } from 'lucide-react';
import { useBackend } from '../context/BackendContext.jsx';
import { apiFetch, readJson } from '../services/apiClient.js';

/**
 * Memory Graph: what the assistant believes about you, why, and your controls.
 * Every fact is derived from your own statements and links back to them.
 */

const STATUS = {
  current: { label: 'current', style: 'border-emerald-400/40 bg-emerald-400/10 text-emerald-300' },
  disputed: { label: 'conflict', style: 'border-amber-400/50 bg-amber-400/10 text-amber-300' },
  temporary: { label: 'for now', style: 'border-sky-400/40 bg-sky-400/10 text-sky-300' },
  tentative: { label: 'unconfirmed', style: 'border-violet-400/40 bg-violet-400/10 text-violet-300' },
  superseded: { label: 'previous', style: 'border-white/15 bg-white/5 text-slate-400' },
  past: { label: 'past', style: 'border-white/15 bg-white/5 text-slate-400' },
  ended: { label: 'ended', style: 'border-white/15 bg-white/5 text-slate-400' },
  expired: { label: 'expired', style: 'border-white/15 bg-white/5 text-slate-400' },
  retracted: { label: 'corrected', style: 'border-rose-400/30 bg-rose-400/5 text-rose-300/80' }
};

const OUTCOME = {
  answer: STATUS.current,
  conflict: STATUS.disputed,
  tentative: STATUS.tentative,
  abstain: { label: "don't know", style: 'border-white/15 bg-white/5 text-slate-400' }
};

const day = (value) => (value ? new Date(value).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '');

function Badge({ kind }) {
  return <span className={`rounded border px-1.5 py-0.5 text-[10px] font-mono uppercase ${kind.style}`}>{kind.label}</span>;
}

function Card({ title, children, aside }) {
  return (
    <section className="rounded-xl border border-white/10 bg-[#0f1422] p-4">
      {title && (
        <div className="mb-3 flex items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-slate-100">{title}</h2>
          {aside}
        </div>
      )}
      {children}
    </section>
  );
}

function ActionButton({ onClick, title, children, tone = 'text-slate-300' }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      className={`flex items-center gap-1 rounded-md border border-white/10 px-2 py-1 text-[11px] hover:bg-white/10 ${tone}`}
    >
      {children}
    </button>
  );
}

function Fact({ fact, onControl }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(null);
  const claim = fact.claim_ids[0];
  const needsYou = fact.status === 'disputed' || fact.status === 'tentative' || fact.needs_review;
  const isEvent = fact.relation === 'event';

  return (
    <li className="rounded-lg border border-white/5 bg-black/20">
      <button type="button" onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 px-3 py-2 text-left">
        {open ? <ChevronDown size={14} className="text-slate-500" /> : <ChevronRight size={14} className="text-slate-500" />}
        <span className="min-w-0 flex-1 truncate text-sm">
          <span className="text-slate-400">
            {fact.subject === 'user' ? '' : `${fact.subject} · `}
            {!isEvent && fact.label}
            {!isEvent && fact.condition ? ` (${fact.condition})` : ''}
            {!isEvent && ':'}
          </span>{' '}
          <span className="text-slate-100">{fact.value}</span>
        </span>
        {fact.pinned && <Pin size={12} className="text-cyan-300" />}
        {fact.needs_review && <span className="text-[10px] text-amber-300">check</span>}
        {fact.valid_to && !isEvent && <span className="text-[11px] text-slate-500">until {day(fact.valid_to)}</span>}
        {isEvent ? (
          <span className="text-[11px] text-slate-500">{day(fact.valid_from || fact.first_recorded)}</span>
        ) : (
          <Badge kind={STATUS[fact.status] || STATUS.current} />
        )}
      </button>

      {open && (
        <div className="space-y-2 border-t border-white/5 px-3 py-2 text-xs text-slate-400">
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {fact.valid_from && <span>true from {day(fact.valid_from)}</span>}
            {fact.valid_to && <span>until {day(fact.valid_to)}</span>}
            <span>you said it {day(fact.first_recorded)}</span>
            <span>{fact.support} source{fact.support === 1 ? '' : 's'}</span>
            <span>confidence {Math.round(fact.confidence * 100)}%</span>
            {fact.note && <span>{fact.note}</span>}
          </div>
          <ul className="space-y-1">
            {fact.evidence.map((item, index) => (
              <li key={`${item.memory_id}-${index}`} className="flex items-start gap-2">
                <span className="shrink-0 text-slate-500">memory #{item.memory_id}</span>
                <span className="flex-1 text-slate-300">“{item.text}”</span>
                <button
                  type="button"
                  title="Delete this memory. Its facts go with it."
                  onClick={() => onControl('delete-source', item.memory_id)}
                  className="text-slate-500 hover:text-rose-300"
                >
                  <Trash2 size={12} />
                </button>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            {needsYou && (
              <ActionButton onClick={() => onControl('confirm', claim)} title="This one is right" tone="text-emerald-300">
                <Check size={12} /> Confirm
              </ActionButton>
            )}
            <ActionButton onClick={() => setDraft(draft === null ? fact.value : null)} title="The value is wrong">
              <Pencil size={12} /> Correct
            </ActionButton>
            <ActionButton onClick={() => onControl('reject', claim)} title="Not true (the memory is kept)" tone="text-rose-300">
              <X size={12} /> Not true
            </ActionButton>
            <ActionButton onClick={() => onControl('pin', claim, !fact.pinned)} title="Never age or flag this fact">
              <Pin size={12} /> {fact.pinned ? 'Unpin' : 'Pin'}
            </ActionButton>
            <label className="flex items-center gap-1 text-[11px]">
              stop using after
              <input
                type="date"
                onChange={(event) => event.target.value && onControl('expire', claim, event.target.value)}
                className="rounded border border-white/10 bg-black/40 px-1 py-0.5 text-slate-200"
              />
            </label>
          </div>
          {draft !== null && (
            <form
              className="flex gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                onControl('correct', claim, draft);
                setDraft(null);
              }}
            >
              <input
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                className="flex-1 rounded-md border border-white/10 bg-black/40 px-2 py-1 text-slate-100"
              />
              <button type="submit" className="rounded-md bg-cyan-500/20 px-3 py-1 text-cyan-200">Save</button>
            </form>
          )}
        </div>
      )}
    </li>
  );
}

export default function MemoryGraph() {
  const { apiStatus } = useBackend();
  const [graph, setGraph] = useState(null);
  const [question, setQuestion] = useState('');
  const [result, setResult] = useState(null);
  const [statement, setStatement] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState('');

  const load = useCallback(async () => {
    const res = await apiFetch('/api/pkg/graph');
    if (res.ok) setGraph(await readJson(res));
  }, []);

  useEffect(() => {
    load().catch(() => setNotice('The backend is not reachable.'));
  }, [load, apiStatus]);

  async function run(label, task) {
    setBusy(label);
    setNotice('');
    try {
      await task();
    } catch {
      setNotice('The backend is not reachable.');
    } finally {
      setBusy('');
    }
  }

  const ask = (event) => {
    event.preventDefault();
    if (!question.trim()) return;
    run('ask', async () => {
      const res = await apiFetch('/api/pkg/ask', { method: 'POST', body: JSON.stringify({ question }) });
      setResult(res.ok ? await readJson(res) : null);
      if (!res.ok) setNotice(`Could not answer (${res.status}).`);
      await load();
    });
  };

  const remember = (event) => {
    event.preventDefault();
    if (!statement.trim()) return;
    run('remember', async () => {
      const res = await apiFetch('/api/pkg/statements', { method: 'POST', body: JSON.stringify({ text: statement }) });
      const body = await readJson(res, {});
      if (body.stored) {
        setStatement('');
        setNotice(`Remembered: ${body.claims.map((c) => `${c.label} → ${c.value}`).join(', ')}`);
      } else {
        setNotice(body.reason || `Could not save (${res.status}).`);
      }
      await load();
    });
  };

  const control = (action, id, value) =>
    run(action, async () => {
      let res;
      if (action === 'confirm') res = await apiFetch(`/api/pkg/claims/${id}/confirm`, { method: 'POST' });
      if (action === 'reject') res = await apiFetch(`/api/pkg/claims/${id}/reject`, { method: 'POST' });
      if (action === 'correct') {
        res = await apiFetch(`/api/pkg/claims/${id}/correct`, { method: 'POST', body: JSON.stringify({ value }) });
      }
      if (action === 'pin') {
        res = await apiFetch(`/api/pkg/claims/${id}/retention`, { method: 'POST', body: JSON.stringify({ pinned: value }) });
      }
      if (action === 'expire') {
        res = await apiFetch(`/api/pkg/claims/${id}/retention`, {
          method: 'POST',
          body: JSON.stringify({ expires_at: `${value}T00:00:00` })
        });
      }
      if (action === 'delete-source') {
        if (!window.confirm(`Delete memory #${id}? Facts that rest only on it disappear.`)) return;
        res = await apiFetch(`/api/memory/memories/${id}`, { method: 'DELETE' });
      }
      if (res && !res.ok) setNotice(`That did not work (${res.status}).`);
      setResult(null);
      await load();
    });

  const facts = graph?.facts || [];
  const attention = facts.filter((f) => f.status === 'disputed' || f.status === 'tentative' || f.needs_review);
  const current = facts.filter((f) => !attention.includes(f) && f.relation !== 'event' && (f.status === 'current' || f.status === 'temporary'));
  const history = facts.filter((f) => !attention.includes(f) && f.relation !== 'event' && !current.includes(f));
  const events = facts.filter((f) => f.relation === 'event').sort((a, b) => (b.valid_from || b.first_recorded).localeCompare(a.valid_from || a.first_recorded));

  return (
    <div className="thin-scrollbar h-full overflow-y-auto p-4">
      <div className="mx-auto max-w-4xl space-y-4">
        <header>
          <h1 className="text-lg font-semibold">Memory Graph</h1>
          <p className="text-xs text-slate-400">
            Facts drawn only from what you typed or said, with when they were true, when you said them, and the source.
            Nothing is overwritten: older values are kept as history.
          </p>
        </header>

        <div className="grid gap-4 md:grid-cols-2">
          <Card title="Tell it something">
            <form onSubmit={remember} className="space-y-2">
              <textarea
                value={statement}
                onChange={(event) => setStatement(event.target.value)}
                rows={2}
                placeholder="e.g. I just moved to Bengaluru."
                className="w-full rounded-md border border-white/10 bg-black/40 px-2 py-1.5 text-sm text-slate-100"
              />
              <button type="submit" disabled={!!busy} className="rounded-md bg-cyan-500/20 px-3 py-1.5 text-xs text-cyan-200">
                Remember
              </button>
            </form>
          </Card>

          <Card title="Ask about yourself">
            <form onSubmit={ask} className="flex gap-2">
              <input
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                placeholder="e.g. Where did I live before Bengaluru?"
                className="flex-1 rounded-md border border-white/10 bg-black/40 px-2 py-1.5 text-sm text-slate-100"
              />
              <button type="submit" disabled={!!busy} className="rounded-md bg-cyan-500/20 px-3 text-cyan-200" aria-label="Ask">
                {busy === 'ask' ? <Loader2 size={14} className="animate-spin" /> : <Search size={14} />}
              </button>
            </form>
            {result && (
              <div className="mt-3 space-y-2 text-sm">
                <div className="flex items-start gap-2">
                  <Badge kind={OUTCOME[result.outcome] || OUTCOME.abstain} />
                  <p className="text-slate-100">{result.text}</p>
                </div>
                {result.sources.length > 0 && (
                  <ul className="space-y-1 text-xs text-slate-400">
                    {result.sources.map((source) => (
                      <li key={source.memory_id}>
                        memory #{source.memory_id} · {day(source.recorded_at)} · “{source.content}”
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </Card>
        </div>

        {notice && <p className="rounded-md border border-white/10 bg-white/5 px-3 py-2 text-xs text-slate-300">{notice}</p>}

        {!graph && <p className="text-xs text-slate-500">Loading…</p>}
        {graph && facts.length === 0 && (
          <p className="text-sm text-slate-400">Nothing yet. Tell it something above, or chat with the assistant.</p>
        )}

        {[
          ['Needs your attention', attention],
          ['What is true now', current],
          ['History', history],
          ['Events', events]
        ].map(([title, list]) =>
          list.length === 0 ? null : (
            <Card key={title} title={title} aside={<span className="text-xs text-slate-500">{list.length}</span>}>
              <ul className="space-y-1.5">
                {list.map((fact) => (
                  <Fact key={`${fact.id}-${fact.status}`} fact={fact} onControl={control} />
                ))}
              </ul>
            </Card>
          )
        )}

        {graph?.summaries?.length > 0 && (
          <Card title="Summaries">
            <ul className="space-y-1 text-xs text-slate-300">
              {graph.summaries.map((item) => (
                <li key={item.summary}>
                  {item.subject === 'user' ? '' : `${item.subject}: `}
                  {item.summary}
                  <span className="text-slate-500"> · from {item.sources.length} memor{item.sources.length === 1 ? 'y' : 'ies'}</span>
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>
    </div>
  );
}
