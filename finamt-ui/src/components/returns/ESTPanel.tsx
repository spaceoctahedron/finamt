import { useState, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import {
  IconChevronDown, IconInfo, IconSend, IconCheck, IconClose, IconWarning,
  IconXml, IconCopy, IconDownload, IconPlusCircle, IconDelete,
} from "../../constants/icons";
import type { PeriodFilter, TaxpayerProfile, ElsterSettings } from "../Sidebar";
import { fmt, EMPTY_ELSTER } from "../Sidebar";
import { LawLink } from "./shared";

// ---------------------------------------------------------------------------
// ESt panel — Einkommensteuererklärung · § 25 EStG · Formular E10
// Backend: GET/PUT /tax/est/inputs · POST /tax/est/calc · /tax/est/xml · /tax/est/submit
// The EÜR profit (Anlage S) is taken from the EÜR calculation on the server.
// ---------------------------------------------------------------------------

type EstChild = {
  first_name: string;
  birth_date: string;
  tax_id:     string;
  months:     number;
  share:      string;
};

type EstInputs = Record<string, string | boolean | number | EstChild[]>;

type EstReport = {
  year:  number;
  gewinn: string;
  eink_selbstaendig: string;
  eink_nichtselbstaendig: string;
  eink_vermietung: string;
  entlastungsbetrag: string;
  gesamtbetrag_einkuenfte: string;
  vorsorge_total: string;
  sonstige_sa_total: string;
  agb_abziehbar: string;
  kinderfreibetrag: string;
  kinder_guenstiger: boolean;
  zve: string;
  est_festgesetzt: string;
  soli: string;
  kirchensteuer: string;
  abgeltungsteuer: string;
  summe_steuer: string;
  anrechenbar: string;
  remaining: string;
  avg_rate: string;
  inputs: { verlustvortrag: string };
  warnings: { code: string }[];
  unsupported_sections: string[];
  euer_attached?: boolean;
};

const EMPTY_CHILD: EstChild = { first_name: "", birth_date: "", tax_id: "", months: 12, share: "0.5" };

const n = (s: string | number | null | undefined) => {
  const v = typeof s === "number" ? s : parseFloat(s ?? "0");
  return isNaN(v) ? 0 : v;
};

type FieldDef = { key: string; wide?: boolean; kind?: "text" | "money" | "bool" };

const PERSON_FIELDS: FieldDef[] = [
  { key: "first_name", kind: "text" }, { key: "last_name", kind: "text" },
  { key: "tax_id", kind: "text" }, { key: "birth_date", kind: "text" },
  { key: "street", kind: "text" }, { key: "house_number", kind: "text" },
  { key: "postal_code", kind: "text" }, { key: "city", kind: "text" },
  { key: "profession", kind: "text" }, { key: "freiber_beruf", kind: "text" },
  { key: "iban", kind: "text", wide: true },
];
const EMPLOYMENT_FIELDS: FieldDef[] = [
  { key: "brutto_lohn" }, { key: "lohnsteuer" }, { key: "lohn_soli" },
  { key: "lohn_kirchensteuer" }, { key: "werbungskosten" },
];
const CAPITAL_FIELDS: FieldDef[] = [{ key: "kap_ertraege" }, { key: "kap_steuer_einbehalten" }];
const RENTAL_FIELDS: FieldDef[] = [{ key: "vermietung_einnahmen" }, { key: "vermietung_werbungskosten" }];
const VORSORGE_FIELDS: FieldDef[] = [
  { key: "rv_beitraege" }, { key: "rv_arbeitgeber" },
  { key: "kv_private", kind: "bool" }, { key: "kv_beitraege" },
  { key: "kv_krankengeld_anteil" }, { key: "pv_beitraege" },
  { key: "kv_zuschuss" }, { key: "sonstige_vorsorge" },
];
const SONDER_FIELDS: FieldDef[] = [
  { key: "spenden" }, { key: "kirchensteuer_gezahlt" },
  { key: "kirchensteuer_erstattet" }, { key: "agb_betrag" },
];
const OTHER_FIELDS: FieldDef[] = [
  { key: "alleinerziehend", kind: "bool" }, { key: "verlustvortrag" }, { key: "vorauszahlungen" },
];

const RELIGIONS = ["none", "rk", "ev", "ak", "other"] as const;

const INPUT_CLS = "w-full border-2 border-black rounded px-1.5 py-0.5 text-xs font-mono bg-white";

function Section({ title, children, defaultOpen = false }: { title: string; children: React.ReactNode; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="border border-amber-300 rounded">
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        className="w-full flex items-center justify-between px-3 py-2 text-left hover:bg-amber-50 transition-colors"
      >
        <span className="text-[10px] font-black uppercase tracking-wider text-black">{title}</span>
        <IconChevronDown className={`w-3.5 h-3.5 text-black shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && <div className="border-t border-amber-200 p-3">{children}</div>}
    </div>
  );
}

function ResultRow({ label, value, bold, indent }: { label: string; value: string; bold?: boolean; indent?: boolean }) {
  return (
    <tr className="border-b border-amber-100 last:border-0">
      <td className={`py-1.5 text-xs font-mono text-black ${bold ? "font-black text-sm" : ""} ${indent ? "pl-4" : ""}`}>{label}</td>
      <td className={`py-1.5 text-right text-xs font-mono text-black whitespace-nowrap pl-6 w-40 ${bold ? "font-black text-sm" : ""}`}>{value}</td>
    </tr>
  );
}

export function ESTPanel({
  period,
  apiBase = "",
  dbPath,
  taxpayer,
  elsterSettings = EMPTY_ELSTER,
  onSubmissionChange,
  receiptsVersion,
  onEditTaxpayer,
  embedded = false,
}: {
  period:              PeriodFilter;
  apiBase?:            string;
  dbPath?:             string | null;
  taxpayer?:           TaxpayerProfile | null;
  elsterSettings?:     ElsterSettings;
  onSubmissionChange?: () => void;
  /** Changes whenever receipts change, so that the EÜR profit is recalculated. */
  receiptsVersion?:    unknown;
  onEditTaxpayer?:     () => void;
  embedded?:           boolean;
}) {
  const { t } = useTranslation();
  const [openState, setOpen] = useState(false);
  const open = embedded || openState;

  const currentYear = new Date().getFullYear();
  const year = period.mode === "all" ? currentYear - 1 : period.year;
  const dbQs = dbPath ? `db=${encodeURIComponent(dbPath)}` : "";

  const [inputs, setInputs]     = useState<EstInputs | null>(null);
  const [saving, setSaving]     = useState(false);
  const [saved, setSaved]       = useState(false);
  const [report, setReport]     = useState<EstReport | null>(null);
  const [loading, setLoading]   = useState(false);
  const [error, setError]       = useState<string | null>(null);

  // ELSTER state
  const [elsterOpen, setElsterOpen]   = useState(false);
  const [validating, setValidating]   = useState(false);
  const [submitting, setSubmitting]   = useState(false);
  const [xmlLoading, setXmlLoading]   = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [validateMsg, setValidateMsg] = useState<string | null>(null);
  const [ticket, setTicket]           = useState<string | null>(null);
  const [savedXml, setSavedXml]       = useState<string | null>(null);
  const [xml, setXml]                 = useState<string | null>(null);
  const [xmlOpen, setXmlOpen]         = useState(false);
  const [xmlCopied, setXmlCopied]     = useState(false);
  const [xmlPart, setXmlPart]         = useState<"est" | "euer">("est");
  const [useTest, setUseTest]         = useState(true);
  const [resultWasTest, setResultWasTest] = useState<boolean | null>(null);
  const [euerTicket, setEuerTicket]   = useState<string | null>(null);
  const [alreadySubmitted, setAlreadySubmitted] = useState<{ submitted_at: string; telenummer?: string } | null>(null);
  const [confirmResubmit, setConfirmResubmit]   = useState(false);

  // ── load stored inputs ───────────────────────────────────────────────
  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    setInputs(null);
    setSaved(false);
    fetch(`${apiBase}/tax/est/inputs?year=${year}${dbQs ? `&${dbQs}` : ""}`, { signal: ctrl.signal })
      .then(async r => {
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? r.statusText);
        return r.json() as Promise<{ inputs: EstInputs }>;
      })
      .then(d => setInputs(d.inputs))
      .catch((e: unknown) => {
        if (e instanceof DOMException && e.name === "AbortError") return;
        setError(e instanceof Error ? e.message : String(e));
      });
    return () => ctrl.abort();
  }, [open, apiBase, dbQs, year]);

  // ── debounced calculation ────────────────────────────────────────────
  const calcSeq = useRef(0);
  useEffect(() => {
    if (!open || !inputs) return;
    const seq = ++calcSeq.current;
    const timer = setTimeout(() => {
      setLoading(true);
      fetch(`${apiBase}/tax/est/calc${dbQs ? `?${dbQs}` : ""}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ year, inputs }),
      })
        .then(async r => {
          const body = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(body.detail ?? r.statusText);
          return body as EstReport;
        })
        .then(d => { if (seq === calcSeq.current) { setReport(d); setError(null); } })
        .catch((e: unknown) => { if (seq === calcSeq.current) setError(e instanceof Error ? e.message : String(e)); })
        .finally(() => { if (seq === calcSeq.current) setLoading(false); });
    }, 400);
    return () => clearTimeout(timer);
  }, [open, apiBase, dbQs, year, inputs, receiptsVersion]);

  function setField(key: string, value: string | boolean) {
    setInputs(prev => (prev ? { ...prev, [key]: value } : prev));
    setSaved(false);
  }

  const children = (inputs?.children as EstChild[] | undefined) ?? [];
  function setChildren(next: EstChild[]) {
    setInputs(prev => (prev ? { ...prev, children: next } : prev));
    setSaved(false);
  }
  function updateChild(i: number, patch: Partial<EstChild>) {
    setChildren(children.map((c, idx) => (idx === i ? { ...c, ...patch } : c)));
  }

  async function saveInputs() {
    if (!inputs) return;
    setSaving(true);
    try {
      const r = await fetch(`${apiBase}/tax/est/inputs${dbQs ? `?${dbQs}` : ""}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ year, inputs }),
      });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(body.detail ?? r.statusText);
      setSaved(true);
      setError(null);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  // ── already submitted (production) ───────────────────────────────────
  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    setAlreadySubmitted(null);
    fetch(`${apiBase}/submissions${dbQs ? `?${dbQs}` : ""}`, { signal: ctrl.signal })
      .then(r => (r.ok ? r.json() : null))
      .then((d: { submissions?: Array<{ type: string; year: number; use_test?: boolean; submitted_at: string; telenummer?: string }> } | null) => {
        const existing = d?.submissions?.find(s => s.type === "est" && s.year === year && !s.use_test);
        setAlreadySubmitted(existing ?? null);
      })
      .catch(() => { /* aborted or offline: no warning */ });
    return () => ctrl.abort();
  }, [open, apiBase, dbQs, year]);

  // ── ELSTER ───────────────────────────────────────────────────────────
  function elsterBody(validateOnly: boolean, part: "est" | "euer" = "est") {
    return JSON.stringify({
      year,
      inputs,
      steuernummer:  taxpayer?.tax_number || undefined,
      hersteller_id: elsterSettings.hersteller_id || undefined,
      cert_password: elsterSettings.cert_pin || undefined,
      use_test:      useTest,
      validate_only: validateOnly,
      part,
    });
  }

  async function previewXml(part: "est" | "euer") {
    setXmlLoading(true);
    setSubmitError(null);
    try {
      const res = await fetch(`${apiBase}/tax/est/xml${dbQs ? `?${dbQs}` : ""}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: elsterBody(true, part),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        throw new Error(err.detail ?? res.statusText);
      }
      setXml(await res.text());
      setXmlPart(part);
      setXmlOpen(true);
    } catch (e: unknown) {
      setSubmitError(e instanceof Error ? e.message : String(e));
    } finally {
      setXmlLoading(false);
    }
  }

  async function callElster(validateOnly: boolean) {
    if (validateOnly) { setValidating(true); setValidateMsg(null); }
    else { setSubmitting(true); setTicket(null); setEuerTicket(null); setSavedXml(null); }
    setSubmitError(null);
    setConfirmResubmit(false);
    try {
      const res = await fetch(`${apiBase}/tax/est/submit${dbQs ? `?${dbQs}` : ""}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: elsterBody(validateOnly),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.success) throw new Error(data.error_message ?? data.message ?? data.detail ?? res.statusText);
      if (validateOnly) {
        setValidateMsg(t("dashboard.est_x_valid"));
      } else {
        const tk = data.telenummer ?? "OK";
        setTicket(tk);
        setEuerTicket(data.parts?.euer?.telenummer ?? null);
        setResultWasTest(useTest);
        if (data.xml_filename) setSavedXml(data.xml_filename);
        if (!useTest) setAlreadySubmitted({ submitted_at: new Date().toISOString(), telenummer: tk });
        onSubmissionChange?.();
      }
    } catch (e: unknown) {
      setSubmitError(e instanceof Error ? e.message : String(e));
    } finally {
      if (validateOnly) setValidating(false); else setSubmitting(false);
    }
  }

  function handleSendClick() {
    if (!useTest && alreadySubmitted) { setConfirmResubmit(true); return; }
    callElster(false);
  }

  async function showSavedXml(filename: string) {
    const qs = `?${dbQs ? `${dbQs}&` : ""}filename=${encodeURIComponent(filename)}`;
    const res = await fetch(`${apiBase}/submissions/file${qs}`);
    if (!res.ok) return;
    setXml(await res.text());
    setXmlPart("est");
    setXmlOpen(true);
  }

  // ── render helpers ───────────────────────────────────────────────────
  function renderField(f: FieldDef) {
    const label = t(`dashboard.est_f_${f.key}`);
    const value = inputs?.[f.key];
    if (f.kind === "bool") {
      return (
        <label key={f.key} className="flex items-center gap-2 cursor-pointer select-none text-xs font-mono text-black col-span-2">
          <input type="checkbox" className="accent-amber-500" checked={!!value} onChange={e => setField(f.key, e.target.checked)} />
          {label}
        </label>
      );
    }
    const isMoney = f.kind !== "text";
    return (
      <label key={f.key} className={`flex flex-col gap-0.5 ${f.wide ? "col-span-2" : ""}`}>
        <span className="text-[10px] font-mono text-black/70">{label}</span>
        <input
          className={`${INPUT_CLS} ${isMoney ? "text-right" : ""}`}
          inputMode={isMoney ? "decimal" : undefined}
          value={String(value ?? "")}
          onChange={e => setField(f.key, e.target.value)}
        />
      </label>
    );
  }

  const grid = (fields: FieldDef[]) => (
    <div className="grid grid-cols-2 gap-x-3 gap-y-2">{fields.map(renderField)}</div>
  );

  const remaining = n(report?.remaining);
  const elsterIncomplete = !elsterSettings.cert_saved || !elsterSettings.hersteller_id || !taxpayer?.tax_number;
  const hasUnsupported = (report?.unsupported_sections.length ?? 0) > 0;
  const busy = validating || submitting || xmlLoading;

  return (
    <div className={embedded ? "bg-white" : "bg-white border-2 border-amber-400 rounded"}>
      <button
        className={`w-full flex items-center justify-between px-4 py-3 transition-colors text-left ${embedded ? "cursor-default" : "hover:bg-amber-50"}`}
        disabled={embedded}
        onClick={() => setOpen(v => !v)}
      >
        <div>
          <h3 className="text-black text-sm font-black tracking-wide">{t("dashboard.est_title")}</h3>
          <p className="text-[10px] text-black font-mono mt-0.5">
            {t("dashboard.decl_annual")} · <LawLink law="§ 25 EStG" href="https://www.gesetze-im-internet.de/estg/__25.html" /> · ESt 1 A + Anlage S · {year}
          </p>
        </div>
        {!embedded && <IconChevronDown className={`w-4 h-4 text-black shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />}
      </button>

      {open && (
        <div className="border-t border-amber-200 p-4 flex flex-col gap-4">
          {error && (
            <div className="text-[11px] text-black bg-white border-2 border-black rounded p-2 font-mono break-words flex items-start gap-1">
              <IconClose className="w-3.5 h-3.5 shrink-0 mt-px" /> {error}
            </div>
          )}

          {/* ── Inputs ─────────────────────────────────────────────── */}
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-black uppercase tracking-wider text-black">{t("dashboard.est_inputs_title")}</span>
            <button
              type="button"
              onClick={saveInputs}
              disabled={!inputs || saving}
              className="inline-flex items-center gap-1 text-[11px] font-black text-black border-2 border-black rounded px-2 py-1 bg-amber-400 hover:bg-amber-500 disabled:opacity-50"
            >
              {saved && <IconCheck className="w-3.5 h-3.5" />}
              {saving ? t("dashboard.est_saving") : saved ? t("dashboard.est_saved") : t("dashboard.est_save")}
            </button>
          </div>

          {inputs && (
            <div className="flex flex-col gap-2">
              <Section title={t("dashboard.est_sec_person")} defaultOpen>
                {grid(PERSON_FIELDS.slice(0, 10))}
                <div className="grid grid-cols-2 gap-x-3 gap-y-2 mt-2">
                  <label className="flex flex-col gap-0.5">
                    <span className="text-[10px] font-mono text-black/70">{t("dashboard.est_f_religion")}</span>
                    <select className={INPUT_CLS} value={String(inputs.religion ?? "none")} onChange={e => setField("religion", e.target.value)}>
                      {RELIGIONS.map(r => <option key={r} value={r}>{t(`dashboard.est_rel_${r}`)}</option>)}
                    </select>
                  </label>
                  <label className="flex flex-col gap-0.5">
                    <span className="text-[10px] font-mono text-black/70">{t("dashboard.est_f_income_type")}</span>
                    <select className={INPUT_CLS} value={String(inputs.income_type ?? "S")} onChange={e => setField("income_type", e.target.value)}>
                      <option value="S">{t("dashboard.est_it_S")}</option>
                      <option value="G">{t("dashboard.est_it_G")}</option>
                    </select>
                  </label>
                  {renderField(PERSON_FIELDS[10])}
                </div>
              </Section>

              <Section title={t("dashboard.est_sec_employment")}>
                <div className="grid grid-cols-2 gap-x-3 gap-y-2">
                  <label className="flex flex-col gap-0.5">
                    <span className="text-[10px] font-mono text-black/70">{t("dashboard.est_f_steuerklasse")}</span>
                    <select className={INPUT_CLS} value={String(inputs.steuerklasse ?? "1")} onChange={e => setField("steuerklasse", e.target.value)}>
                      {["1", "2", "3", "4", "5", "6"].map(c => <option key={c} value={c}>{c}</option>)}
                    </select>
                  </label>
                  <span />
                  {EMPLOYMENT_FIELDS.map(renderField)}
                </div>
              </Section>

              <Section title={t("dashboard.est_sec_capital")}>{grid(CAPITAL_FIELDS)}</Section>
              <Section title={t("dashboard.est_sec_rental")}>{grid(RENTAL_FIELDS)}</Section>
              <Section title={t("dashboard.est_sec_vorsorge")}>{grid(VORSORGE_FIELDS)}</Section>
              <Section title={t("dashboard.est_sec_sonder")}>{grid(SONDER_FIELDS)}</Section>

              <Section title={`${t("dashboard.est_sec_children")} (${children.length})`}>
                <div className="flex flex-col gap-2">
                  {children.length === 0 && (
                    <p className="text-[11px] font-mono text-black/70">{t("dashboard.est_child_none")}</p>
                  )}
                  {children.map((c, i) => (
                    <div key={i} className="grid grid-cols-12 gap-1 items-end">
                      <label className="col-span-3 flex flex-col gap-0.5">
                        <span className="text-[10px] font-mono text-black/70">{t("dashboard.est_child_name")}</span>
                        <input className={INPUT_CLS} value={c.first_name} onChange={e => updateChild(i, { first_name: e.target.value })} />
                      </label>
                      <label className="col-span-2 flex flex-col gap-0.5">
                        <span className="text-[10px] font-mono text-black/70">{t("dashboard.est_child_birth")}</span>
                        <input className={INPUT_CLS} value={c.birth_date} onChange={e => updateChild(i, { birth_date: e.target.value })} />
                      </label>
                      <label className="col-span-3 flex flex-col gap-0.5">
                        <span className="text-[10px] font-mono text-black/70">{t("dashboard.est_child_tax_id")}</span>
                        <input className={INPUT_CLS} value={c.tax_id} onChange={e => updateChild(i, { tax_id: e.target.value })} />
                      </label>
                      <label className="col-span-1 flex flex-col gap-0.5">
                        <span className="text-[10px] font-mono text-black/70">{t("dashboard.est_child_months")}</span>
                        <input
                          className={`${INPUT_CLS} text-right`}
                          inputMode="numeric"
                          value={c.months}
                          onChange={e => updateChild(i, { months: Math.max(0, Math.min(12, parseInt(e.target.value, 10) || 0)) })}
                        />
                      </label>
                      <select className={`col-span-2 ${INPUT_CLS}`} value={c.share} onChange={e => updateChild(i, { share: e.target.value })}>
                        <option value="0.5">{t("dashboard.est_child_share_half")}</option>
                        <option value="1">{t("dashboard.est_child_share_full")}</option>
                      </select>
                      <button type="button" className="col-span-1 flex justify-center pb-1 text-black hover:text-red-700" onClick={() => setChildren(children.filter((_, idx) => idx !== i))}>
                        <IconDelete className="w-4 h-4" />
                      </button>
                    </div>
                  ))}
                  <div>
                    <button
                      type="button"
                      className="inline-flex items-center gap-1 text-[11px] font-black text-black border-2 border-black rounded px-2 py-1 bg-amber-400 hover:bg-amber-500"
                      onClick={() => setChildren([...children, { ...EMPTY_CHILD }])}
                    >
                      <IconPlusCircle className="w-4 h-4" />{t("dashboard.est_child_add")}
                    </button>
                  </div>
                </div>
              </Section>

              <Section title={t("dashboard.est_sec_other")}>{grid(OTHER_FIELDS)}</Section>
            </div>
          )}

          {/* ── Results ────────────────────────────────────────────── */}
          <div className="flex flex-col gap-2">
            <div className="flex items-baseline gap-2 border-b-2 border-black pb-1">
              <span className="text-[10px] font-black uppercase tracking-wider text-black">{t("dashboard.est_results_title")}</span>
              {loading && <span className="text-[10px] font-mono text-black/70">{t("dashboard.est_loading")}</span>}
            </div>

            {report && (
              <>
                <table className="w-full border-collapse">
                  <tbody>
                    <ResultRow label={t("dashboard.est_r_gewinn")} value={fmt(n(report.eink_selbstaendig))} />
                    {n(report.eink_nichtselbstaendig) !== 0 && <ResultRow label={t("dashboard.est_r_eink_n")} value={fmt(n(report.eink_nichtselbstaendig))} />}
                    {n(report.eink_vermietung) !== 0 && <ResultRow label={t("dashboard.est_r_eink_v")} value={fmt(n(report.eink_vermietung))} />}
                    {n(report.entlastungsbetrag) !== 0 && <ResultRow label={t("dashboard.est_r_entlastung")} value={`− ${fmt(n(report.entlastungsbetrag))}`} />}
                    <ResultRow label={t("dashboard.est_r_gde")} value={fmt(n(report.gesamtbetrag_einkuenfte))} bold />
                    <ResultRow label={t("dashboard.est_r_vorsorge")} value={`− ${fmt(n(report.vorsorge_total))}`} indent />
                    <ResultRow label={t("dashboard.est_r_sonst_sa")} value={`− ${fmt(n(report.sonstige_sa_total))}`} indent />
                    {n(report.agb_abziehbar) !== 0 && <ResultRow label={t("dashboard.est_r_agb")} value={`− ${fmt(n(report.agb_abziehbar))}`} indent />}
                    {n(report.inputs.verlustvortrag) !== 0 && <ResultRow label={t("dashboard.est_r_verlustvortrag")} value={`− ${fmt(n(report.inputs.verlustvortrag))}`} indent />}
                    {report.kinder_guenstiger && <ResultRow label={t("dashboard.est_r_kfb")} value={`− ${fmt(n(report.kinderfreibetrag))}`} indent />}
                    <ResultRow label={t("dashboard.est_r_zve")} value={fmt(n(report.zve))} bold />
                    <ResultRow label={t("dashboard.est_r_est")} value={fmt(n(report.est_festgesetzt))} />
                    <ResultRow label={t("dashboard.est_r_soli")} value={fmt(n(report.soli))} />
                    {n(report.kirchensteuer) !== 0 && <ResultRow label={t("dashboard.est_r_kist")} value={fmt(n(report.kirchensteuer))} />}
                    {n(report.abgeltungsteuer) !== 0 && <ResultRow label={t("dashboard.est_r_abgeltung")} value={fmt(n(report.abgeltungsteuer))} />}
                    <ResultRow label={t("dashboard.est_r_sum")} value={fmt(n(report.summe_steuer))} bold />
                    <ResultRow label={t("dashboard.est_r_anrechenbar")} value={`− ${fmt(n(report.anrechenbar))}`} indent />
                    <ResultRow
                      label={remaining > 0 ? t("dashboard.est_r_owed") : t("dashboard.est_r_refund")}
                      value={fmt(Math.abs(remaining))}
                      bold
                    />
                    <ResultRow label={t("dashboard.est_r_avg")} value={`${(n(report.avg_rate) * 100).toFixed(2)} %`} indent />
                  </tbody>
                </table>

                {report.kinder_guenstiger && (
                  <p className="text-[10px] font-mono text-black/70 flex items-start gap-1">
                    <IconInfo className="w-3 h-3 shrink-0 mt-px" /> {t("dashboard.est_kinder_guenstiger")}
                  </p>
                )}
                {report.warnings.map(w => (
                  <div key={w.code} className="text-[11px] text-black bg-amber-50 border border-amber-500 rounded p-2 flex items-start gap-1.5">
                    <IconWarning className="w-3.5 h-3.5 shrink-0 mt-px" /> {t(`dashboard.est_warn_${w.code}`, { defaultValue: w.code })}
                  </div>
                ))}
                {hasUnsupported && (
                  <div className="text-[11px] text-black bg-white border-2 border-black rounded p-2 flex items-start gap-1.5">
                    <IconWarning className="w-3.5 h-3.5 shrink-0 mt-px" />
                    {t("dashboard.est_unsupported", { list: report.unsupported_sections.join(", ") })}
                  </div>
                )}
              </>
            )}
          </div>

          <p className="text-[10px] text-black font-mono leading-relaxed flex items-start gap-1">
            <IconInfo className="w-3 h-3 shrink-0 mt-px" /> {t("dashboard.est_disclaimer")}
          </p>

          {/* ── ELSTER section ─────────────────────────────────────── */}
          <div className="border border-amber-300 rounded-lg bg-amber-50">
            <button className="w-full flex items-center justify-between px-3 py-2 text-left" onClick={() => setElsterOpen(v => !v)}>
              <span className="text-[11px] font-black uppercase tracking-wider text-black flex items-center gap-1.5">
                <IconSend className="w-3.5 h-3.5 shrink-0" /> {t("dashboard.est_x_title")}
                {ticket && <span className="ml-2 text-black normal-case font-mono flex items-center gap-1"><IconCheck className="w-3 h-3" />{ticket}</span>}
              </span>
              <IconChevronDown className={`w-3.5 h-3.5 text-black shrink-0 transition-transform ${elsterOpen ? "rotate-180" : ""}`} />
            </button>

            {elsterOpen && (
              <div className="px-3 pb-3 flex flex-col gap-2.5 text-[11px]">
                <div className="text-[10px] text-black/60 font-mono grid grid-cols-2 gap-x-4 gap-y-0.5 bg-white border border-amber-200 rounded px-2 py-1.5">
                  <span>Steuernr.: <strong className="text-black">{taxpayer?.tax_number || "—"}</strong></span>
                  <span>Hersteller-ID: <strong className="text-black">{elsterSettings.hersteller_id || "—"}</strong></span>
                  <span className="col-span-2">Zertifikat: <strong className="text-black">{elsterSettings.cert_saved ? "ok" : "—"}</strong></span>
                </div>

                {elsterIncomplete && (
                  <p className="text-[10px] text-black font-mono flex items-start gap-1">
                    <IconInfo className="w-3 h-3 shrink-0 mt-px" />
                    <span>{t("dashboard.est_x_incomplete")}{onEditTaxpayer && <button className="ml-1 underline font-bold" onClick={onEditTaxpayer}>→</button>}</span>
                  </p>
                )}

                <p className="text-[10px] text-black font-mono flex items-start gap-1">
                  <IconInfo className="w-3 h-3 shrink-0 mt-px" />
                  <span>{t(report?.euer_attached === false ? "dashboard.est_x_no_euer" : "dashboard.est_x_two_docs")}</span>
                </p>

                <label className="flex items-center gap-2 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={useTest}
                    onChange={e => {
                      setUseTest(e.target.checked);
                      // A previous result belongs to the other mode — never show it as if it were new.
                      setTicket(null); setEuerTicket(null); setSavedXml(null);
                      setSubmitError(null); setValidateMsg(null); setResultWasTest(null);
                      setConfirmResubmit(false);
                    }}
                    className="accent-amber-500"
                  />
                  <span className="text-black">{t("dashboard.est_x_test_mode")}</span>
                </label>

                {!useTest && (
                  <div className="text-black font-bold text-[10px] border border-amber-500 rounded p-2 bg-amber-50 flex items-start gap-1.5">
                    <IconWarning className="w-3.5 h-3.5 shrink-0 mt-px" /> <span>{t("dashboard.est_x_prod_warning")}</span>
                  </div>
                )}

                {alreadySubmitted && !useTest && !ticket && (
                  <div className="text-[10px] text-black border-2 border-amber-500 bg-amber-50 rounded p-2 flex items-start gap-1.5">
                    <IconWarning className="w-3.5 h-3.5 shrink-0 mt-px" />
                    <span>
                      <strong>{t("dashboard.est_x_already")}</strong> {new Date(alreadySubmitted.submitted_at).toLocaleDateString()}
                      {alreadySubmitted.telenummer ? ` · ${t("dashboard.est_x_ticket")}: ${alreadySubmitted.telenummer}` : ""}
                    </span>
                  </div>
                )}

                {confirmResubmit && (
                  <div className="border-2 border-black rounded p-3 bg-white flex flex-col gap-2 shadow-[4px_4px_0_#000]">
                    <p className="text-[11px] font-black text-black">{t("dashboard.est_x_resubmit_q")}</p>
                    <div className="flex gap-2">
                      <button
                        onClick={() => setConfirmResubmit(false)}
                        className="px-3 py-1 text-xs font-black rounded border-2 border-black bg-white text-black hover:bg-amber-50"
                      >
                        {t("dashboard.est_x_cancel")}
                      </button>
                      <button
                        onClick={() => callElster(false)}
                        className="px-3 py-1 text-xs font-black rounded border-2 border-black bg-black text-amber-400 hover:bg-black/80"
                      >
                        {t("dashboard.est_x_send_anyway")}
                      </button>
                    </div>
                  </div>
                )}

                <div className="flex gap-2 pt-0.5 flex-wrap">
                  <button
                    className="border border-black rounded px-3 py-1 text-[11px] font-bold bg-white hover:bg-amber-100 transition-colors disabled:opacity-50 flex items-center gap-1"
                    onClick={() => previewXml("est")}
                    disabled={!inputs || busy}
                  >
                    <IconXml className="w-3.5 h-3.5" />
                    {xmlLoading ? t("dashboard.est_x_loading") : t("dashboard.est_x_xml")}
                  </button>
                  <button
                    className="border border-black rounded px-3 py-1 text-[11px] font-bold bg-white hover:bg-amber-100 transition-colors disabled:opacity-50 flex items-center gap-1"
                    onClick={() => previewXml("euer")}
                    disabled={!inputs || busy}
                  >
                    <IconXml className="w-3.5 h-3.5" />
                    {t("dashboard.est_x_xml_euer")}
                  </button>
                  <button
                    className="border border-amber-400 rounded px-3 py-1 text-[11px] font-bold bg-white hover:bg-amber-100 transition-colors disabled:opacity-50"
                    onClick={() => callElster(true)}
                    disabled={!inputs || busy}
                  >
                    {validating ? t("dashboard.est_x_validating") : t("dashboard.est_x_validate")}
                  </button>
                  <button
                    className="rounded px-3 py-1 text-[11px] font-bold transition-colors disabled:opacity-50 bg-amber-400 hover:bg-amber-500 text-black border border-amber-500"
                    onClick={handleSendClick}
                    disabled={!inputs || busy}
                  >
                    {submitting ? t("dashboard.est_x_sending") : useTest ? t("dashboard.est_x_send_test") : t("dashboard.est_x_send_prod")}
                  </button>
                </div>

                {validateMsg && !submitError && (
                  <div className="text-[10px] text-black bg-amber-50 border border-amber-300 rounded p-1.5">{validateMsg}</div>
                )}
                {ticket && !submitError && (
                  <div className="text-[11px] text-black bg-amber-400 border-2 border-amber-500 rounded p-2.5 flex flex-col gap-1 shadow-[2px_2px_0_#000]">
                    <div className="flex items-center gap-1.5 font-black">
                      <IconCheck className="w-4 h-4 shrink-0" /> {resultWasTest ? t("dashboard.est_x_ok_test") : t("dashboard.est_x_ok_prod")}
                    </div>
                    {euerTicket && (
                      <div className="font-mono text-[10px]">{t("dashboard.est_x_ticket_euer")}: <strong>{euerTicket}</strong></div>
                    )}
                    <div className="font-mono text-[10px]">{t("dashboard.est_x_ticket")}: <strong>{ticket}</strong></div>
                    {savedXml && (
                      <div className="text-[10px] mt-0.5">
                        {t("dashboard.est_x_xml_saved")}: <span className="font-mono">{savedXml}</span>
                        <button className="ml-2 underline font-bold text-black hover:no-underline" onClick={() => showSavedXml(savedXml)}>
                          {t("dashboard.est_x_view")}
                        </button>
                      </div>
                    )}
                  </div>
                )}
                {submitError && (
                  <div className="text-[10px] text-black bg-white border border-black rounded p-1.5 font-mono break-words flex items-start gap-1">
                    <IconClose className="w-3.5 h-3.5 shrink-0 mt-px" /> {submitError}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* ── XML preview modal ─────────────────────────────────────── */}
      {xmlOpen && xml && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
          <div className="relative bg-white border-2 border-black shadow-[4px_4px_0_#000] rounded w-[90vw] max-w-4xl h-[80vh] flex flex-col">
            <div className="flex items-center justify-between px-4 py-2 border-b-2 border-black bg-amber-50">
              <span className="text-xs font-black uppercase tracking-wider">ELSTER XML · {xmlPart === "euer" ? "EÜR" : "ESt"} {year}</span>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => { navigator.clipboard.writeText(xml).then(() => { setXmlCopied(true); setTimeout(() => setXmlCopied(false), 2000); }); }}
                  className="flex items-center gap-1 text-[10px] font-black px-2 py-1 rounded border border-black hover:bg-amber-100 transition-colors"
                >
                  <IconCopy className="w-3.5 h-3.5" />
                  {xmlCopied ? t("dashboard.est_x_copied") : t("dashboard.est_x_copy")}
                </button>
                <button
                  onClick={() => {
                    const url = URL.createObjectURL(new Blob([xml], { type: "application/xml" }));
                    const a = document.createElement("a");
                    a.href = url; a.download = `${xmlPart === "euer" ? "EUER" : "ESt"}_${year}_ELSTER.xml`; a.click();
                    URL.revokeObjectURL(url);
                  }}
                  className="flex items-center gap-1 text-[10px] font-black px-2 py-1 rounded border border-black hover:bg-amber-100 transition-colors"
                >
                  <IconDownload className="w-3.5 h-3.5" />
                  {t("dashboard.est_x_download")}
                </button>
                <button
                  onClick={() => setXmlOpen(false)}
                  className="text-[10px] font-black px-2 py-1 rounded border border-black hover:bg-black hover:text-white transition-colors"
                >
                  {t("dashboard.est_x_close")}
                </button>
              </div>
            </div>
            <pre className="flex-1 overflow-auto p-4 text-[10px] font-mono text-black leading-relaxed whitespace-pre select-all">{xml}</pre>
          </div>
        </div>
      )}
    </div>
  );
}
