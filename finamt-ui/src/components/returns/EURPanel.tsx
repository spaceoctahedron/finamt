import { Fragment, useState, useEffect, useMemo } from "react";
import { useTranslation } from "react-i18next";
import { IconChevronDown, IconInfo, IconWarning, IconDownload } from "../../constants/icons";
import type { Receipt, PeriodFilter, TaxpayerProfile } from "../Sidebar";
import { fmt } from "../Sidebar";
import { LawLink, ElsterTip } from "./shared";

// ---------------------------------------------------------------------------
// EÜR panel — Einnahmenüberschussrechnung · § 4 Abs. 3 EStG · Anlage EÜR
// Backend: GET /tax/eur  (finamt.tax.eur.generate_eur)
// ---------------------------------------------------------------------------

type EurEntry = {
  receipt_id: string;
  date:       string | null;
  vendor:     string | null;
  category:   string | null;
  subcategory: string | null;
  amount:     string;
  note:       string | null;
};

type EurLine = {
  field_id: string;
  label:    string;
  section:  "einnahmen" | "ausgaben" | "memo";
  amount:   string;
  count:    number;
  note:     string | null;
  entries:  EurEntry[];
};

type EurExcluded = {
  reason:      string;
  receipt_id:  string;
  date:        string | null;
  vendor:      string | null;
  category:    string | null;
  subcategory: string | null;
  amount:      string;
  currency:    string;
};

type EurAsset = {
  receipt_id:        string;
  date:              string | null;
  vendor:            string | null;
  subcategory:       string | null;
  cost:              string;
  useful_life_years: number;
  afa_year:          string;
  afa_before:        string;
  book_value_end:    string;
};

type EurConverted = {
  receipt_id: string;
  date:       string;
  vendor:     string | null;
  currency:   string;
  amount:     string;
  rate:       string;
  amount_eur: string;
};

type EurReport = {
  year:             number;
  kleinunternehmer: boolean;
  skipped_count:    number;
  total_einnahmen:  string;
  total_ausgaben:   string;
  gewinn:           string;
  einnahmen:        EurLine[];
  ausgaben:         EurLine[];
  memo:             EurLine[];
  excluded:         EurExcluded[];
  assets:           EurAsset[];
  converted:        EurConverted[];
  warnings:         { code: string; count: number }[];
};

const n = (s: string | number | null | undefined) => {
  const v = typeof s === "number" ? s : parseFloat(s ?? "0");
  return isNaN(v) ? 0 : v;
};

function download(filename: string, mime: string, content: string) {
  const url = URL.createObjectURL(new Blob([content], { type: mime }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function csvCell(v: string | number | null | undefined): string {
  const s = v == null ? "" : String(v);
  return /[;"\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

function Disclosure({ title, count, children }: { title: string; count?: number; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border border-amber-300 rounded">
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        className="w-full flex items-center justify-between px-3 py-2 text-left hover:bg-amber-50 transition-colors"
      >
        <span className="text-[10px] font-black uppercase tracking-wider text-black">
          {title}{count != null && <span className="ml-2 font-mono text-black/70">({count})</span>}
        </span>
        <IconChevronDown className={`w-3.5 h-3.5 text-black shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      {open && <div className="border-t border-amber-200 p-3 overflow-x-auto">{children}</div>}
    </div>
  );
}

function LineTable({ lines }: { lines: EurLine[] }) {
  const { t } = useTranslation();
  const [openIds, setOpenIds] = useState<Set<string>>(new Set());
  const toggle = (id: string) =>
    setOpenIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });

  if (lines.length === 0) {
    return <p className="text-xs font-mono text-black/70 py-2">{t("dashboard.eur_no_lines")}</p>;
  }

  return (
    <table className="w-full border-collapse">
      <thead>
        <tr className="border-b-2 border-black">
          <th className="pb-1.5 text-left text-[10px] font-bold uppercase tracking-wider text-black/70 w-24">{t("dashboard.eur_col_field")}</th>
          <th className="pb-1.5 text-left text-[10px] font-black uppercase tracking-wider text-black">{t("dashboard.eur_col_position")}</th>
          <th className="pb-1.5 text-right text-[10px] font-bold uppercase tracking-wider text-black/70 w-16">{t("dashboard.eur_col_count")}</th>
          <th className="pb-1.5 text-right text-[10px] font-bold uppercase tracking-wider text-black/70 w-32">{t("dashboard.eur_col_amount")}</th>
        </tr>
      </thead>
      <tbody>
        {lines.map(ln => {
          const isOpen = openIds.has(ln.field_id);
          return (
            <Fragment key={ln.field_id}>
              <tr
                className="border-b border-amber-100 cursor-pointer hover:bg-amber-50"
                onClick={() => toggle(ln.field_id)}
              >
                <td className="py-1.5 pr-3 text-[11px] font-mono font-bold text-black">{ln.field_id}</td>
                <td className="py-1.5 text-xs text-black">
                  <span className="inline-flex items-center gap-0.5">
                    <IconChevronDown className={`w-3 h-3 text-black/70 transition-transform ${isOpen ? "rotate-180" : ""}`} />
                    {ln.label}
                    {ln.note && <ElsterTip lines={[ln.note]} />}
                  </span>
                </td>
                <td className="py-1.5 text-right font-mono text-xs text-black/70">{ln.count}</td>
                <td className="py-1.5 text-right font-mono text-xs font-bold text-black whitespace-nowrap">{fmt(n(ln.amount))}</td>
              </tr>
              {isOpen && ln.entries.map((e, i) => (
                <tr key={`${ln.field_id}-${e.receipt_id}-${i}`} className="border-b border-amber-100 bg-amber-50">
                  <td />
                  <td colSpan={2} className="py-1 pl-5 text-[11px] font-mono text-black/70">
                    {e.date ?? "—"} · {e.vendor ?? "—"}
                    {e.subcategory ? ` · ${e.subcategory}` : ""}{e.note ? ` · ${e.note}` : ""}
                  </td>
                  <td className="py-1 text-right font-mono text-[11px] text-black/70 whitespace-nowrap">{fmt(n(e.amount))}</td>
                </tr>
              ))}
            </Fragment>
          );
        })}
        <tr className="border-t-2 border-black">
          <td />
          <td className="pt-2 text-xs font-black uppercase tracking-wider text-black">{t("dashboard.eur_sum")}</td>
          <td />
          <td className="pt-2 text-right font-mono text-sm font-black text-black whitespace-nowrap">
            {fmt(lines.reduce((s, l) => s + n(l.amount), 0))}
          </td>
        </tr>
      </tbody>
    </table>
  );
}

export function EURPanel({
  allReceipts,
  period,
  apiBase = "",
  dbPath,
  taxpayer,
  onUpdateTaxpayer,
  embedded = false,
}: {
  allReceipts:       Receipt[];
  period:            PeriodFilter;
  apiBase?:          string;
  dbPath?:           string | null;
  taxpayer?:         TaxpayerProfile | null;
  onUpdateTaxpayer?: (patch: Partial<TaxpayerProfile>) => void;
  /** Rendered as a tab inside the returns overview: always open, no own card chrome. */
  embedded?:         boolean;
}) {
  const { t } = useTranslation();
  const [openState, setOpen] = useState(false);
  const open = embedded || openState;

  const currentYear = new Date().getFullYear();
  const year = period.mode === "all" ? currentYear - 1 : period.year;
  const kleinunternehmer = !!taxpayer?.kleinunternehmer;

  const [report, setReport]   = useState<EurReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError]     = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    const params = new URLSearchParams({ year: String(year), kleinunternehmer: String(kleinunternehmer) });
    if (dbPath) params.set("db", dbPath);
    setLoading(true);
    setError(null);
    fetch(`${apiBase}/tax/eur?${params.toString()}`, { signal: ctrl.signal })
      .then(async r => {
        if (!r.ok) {
          const err = await r.json().catch(() => ({ detail: r.statusText }));
          throw new Error(err.detail ?? r.statusText);
        }
        return r.json() as Promise<EurReport>;
      })
      .then(d => { setReport(d); setLoading(false); })
      .catch((e: unknown) => {
        if (e instanceof DOMException && e.name === "AbortError") return;
        setError(e instanceof Error ? e.message : String(e));
        setLoading(false);
      });
    return () => ctrl.abort();
  }, [open, apiBase, dbPath, year, kleinunternehmer, allReceipts]);

  const gewinn = n(report?.gewinn);

  const excludedByReason = useMemo(() => {
    const out: Record<string, EurExcluded[]> = {};
    for (const x of report?.excluded ?? []) (out[x.reason] ??= []).push(x);
    return out;
  }, [report]);

  function exportCsv() {
    if (!report) return;
    const rows: string[][] = [["field_id", "section", "label", "amount"]];
    for (const ln of [...report.einnahmen, ...report.ausgaben, ...report.memo]) {
      rows.push([ln.field_id, ln.section, ln.label, ln.amount]);
    }
    rows.push(["", "total", "total_einnahmen", report.total_einnahmen]);
    rows.push(["", "total", "total_ausgaben", report.total_ausgaben]);
    rows.push(["", "total", "gewinn", report.gewinn]);
    download(
      `euer_${report.year}.csv`,
      "text/csv;charset=utf-8",
      rows.map(r => r.map(csvCell).join(";")).join("\n"),
    );
  }

  function exportJson() {
    if (!report) return;
    download(`euer_${report.year}.json`, "application/json", JSON.stringify(report, null, 2));
  }

  return (
    <div className={embedded ? "bg-white" : "bg-white border-2 border-amber-400 rounded"}>
      <button
        className={`w-full flex items-center justify-between px-4 py-3 transition-colors text-left ${embedded ? "cursor-default" : "hover:bg-amber-50"}`}
        disabled={embedded}
        onClick={() => setOpen(v => !v)}
      >
        <div>
          <h3 className="text-black text-sm font-black tracking-wide">{t("dashboard.eur_title")}</h3>
          <p className="text-[10px] text-black font-mono mt-0.5">
            {t("dashboard.decl_annual")} · <LawLink law="§ 4 Abs. 3 EStG" href="https://www.gesetze-im-internet.de/estg/__4.html" /> · Anlage EÜR · {year}
          </p>
        </div>
        {!embedded && <IconChevronDown className={`w-4 h-4 text-black shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />}
      </button>

      {open && (
        <div className="border-t border-amber-200 p-4 flex flex-col gap-4">

          {/* Year badge + Kleinunternehmer toggle + exports */}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <div className="flex items-center gap-2">
              <span className="text-[10px] font-bold uppercase text-black">{t("dashboard.jab_year")}</span>
              <span className="text-xs font-black font-mono text-black bg-amber-100 border border-amber-300 rounded px-2 py-0.5">{year}</span>
              {period.mode === "all" && (
                <span className="text-[10px] text-black font-mono">← {t("dashboard.jab_year_hint_all")}</span>
              )}
            </div>

            <label className="inline-flex items-center gap-2 text-[10px] font-bold uppercase text-black cursor-pointer">
              <input
                type="checkbox"
                checked={kleinunternehmer}
                disabled={!onUpdateTaxpayer}
                onChange={e => onUpdateTaxpayer?.({ kleinunternehmer: e.target.checked })}
                className="accent-amber-500 w-3.5 h-3.5"
              />
              {t("dashboard.eur_kleinunternehmer")}
              <ElsterTip lines={[t("dashboard.eur_kleinunternehmer_tip")]} />
            </label>

            <div className="flex items-center gap-2 ml-auto">
              <button
                type="button"
                onClick={exportCsv}
                disabled={!report}
                className="inline-flex items-center gap-1 text-[10px] font-black uppercase border-2 border-black rounded px-2 py-1 bg-amber-400 hover:bg-amber-500 disabled:opacity-40 transition-colors"
              >
                <IconDownload className="w-3 h-3" /> CSV
              </button>
              <button
                type="button"
                onClick={exportJson}
                disabled={!report}
                className="inline-flex items-center gap-1 text-[10px] font-black uppercase border-2 border-black rounded px-2 py-1 bg-white hover:bg-amber-50 disabled:opacity-40 transition-colors"
              >
                <IconDownload className="w-3 h-3" /> JSON
              </button>
            </div>
          </div>

          {loading && !report && (
            <p className="text-xs font-mono text-black/70">{t("dashboard.eur_loading")}</p>
          )}
          {error && (
            <div className="flex items-start gap-2 bg-white border-2 border-black rounded p-3">
              <IconWarning className="w-4 h-4 text-red-700 shrink-0 mt-0.5" />
              <span className="text-xs font-mono text-red-700 break-words">{error}</span>
            </div>
          )}

          {report && (
            <>
              {/* Summary cards */}
              <div className="grid grid-cols-3 gap-3">
                <div className="border-2 border-black rounded p-3 bg-white">
                  <div className="text-[10px] font-bold uppercase text-black/70">{t("dashboard.eur_total_einnahmen")}</div>
                  <div className="text-sm font-black font-mono text-black mt-1">{fmt(n(report.total_einnahmen))}</div>
                </div>
                <div className="border-2 border-black rounded p-3 bg-white">
                  <div className="text-[10px] font-bold uppercase text-black/70">{t("dashboard.eur_total_ausgaben")}</div>
                  <div className="text-sm font-black font-mono text-black mt-1">{fmt(n(report.total_ausgaben))}</div>
                </div>
                <div className="border-2 border-black rounded p-3 bg-amber-100">
                  <div className="text-[10px] font-bold uppercase text-black/70">
                    {gewinn < 0 ? t("dashboard.eur_verlust") : t("dashboard.eur_gewinn")}
                  </div>
                  <div className={`text-sm font-black font-mono mt-1 ${gewinn < 0 ? "text-red-700" : "text-black"}`}>
                    {fmt(gewinn)}
                  </div>
                </div>
              </div>

              {/* Warnings */}
              {report.warnings.length > 0 && (
                <div className="flex flex-col gap-1.5 bg-amber-50 border-2 border-amber-500 rounded p-3">
                  {report.warnings.map(w => (
                    <div key={w.code} className="flex items-start gap-2">
                      <IconWarning className="w-3.5 h-3.5 text-black shrink-0 mt-0.5" />
                      <span className="text-[11px] text-black">{t(`dashboard.eur_warn_${w.code}`, { n: w.count })}</span>
                    </div>
                  ))}
                </div>
              )}

              {/* Einnahmen */}
              <div className="flex flex-col gap-1">
                <span className="text-[10px] font-black uppercase tracking-wider text-black">{t("dashboard.eur_section_einnahmen")}</span>
                <LineTable lines={report.einnahmen} />
              </div>

              {/* Ausgaben */}
              <div className="flex flex-col gap-1">
                <span className="text-[10px] font-black uppercase tracking-wider text-black">{t("dashboard.eur_section_ausgaben")}</span>
                <LineTable lines={report.ausgaben} />
              </div>

              {/* Gewinn */}
              <div className="flex items-center justify-between border-t-2 border-black pt-2">
                <span className="text-xs font-black uppercase tracking-wider text-black">
                  {gewinn < 0 ? t("dashboard.eur_verlust") : t("dashboard.eur_gewinn")}
                </span>
                <span className={`font-mono text-base font-black ${gewinn < 0 ? "text-red-700" : "text-black"}`}>{fmt(gewinn)}</span>
              </div>

              {/* Memo: Entnahmen / Einlagen */}
              {report.memo.length > 0 && (
                <div className="flex flex-col gap-1">
                  <span className="text-[10px] font-black uppercase tracking-wider text-black">{t("dashboard.eur_section_memo")}</span>
                  <LineTable lines={report.memo} />
                </div>
              )}

              {/* Anlagenverzeichnis */}
              {report.assets.length > 0 && (
                <Disclosure title={t("dashboard.eur_assets")} count={report.assets.length}>
                  <table className="w-full border-collapse text-[11px] font-mono">
                    <thead>
                      <tr className="border-b-2 border-black text-black/70">
                        <th className="pb-1 text-left font-bold">{t("dashboard.eur_asset_item")}</th>
                        <th className="pb-1 text-right font-bold pl-3">{t("dashboard.eur_asset_cost")}</th>
                        <th className="pb-1 text-right font-bold pl-3">{t("dashboard.eur_asset_life")}</th>
                        <th className="pb-1 text-right font-bold pl-3">{t("dashboard.eur_asset_afa", { year: report.year })}</th>
                        <th className="pb-1 text-right font-bold pl-3">{t("dashboard.eur_asset_book")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.assets.map((a, i) => (
                        <tr key={`${a.receipt_id}-${i}`} className="border-b border-amber-100 text-black">
                          <td className="py-1">{a.date ?? "—"} · {a.vendor ?? "—"}{a.subcategory ? ` · ${a.subcategory}` : ""}</td>
                          <td className="py-1 text-right pl-3 whitespace-nowrap">{fmt(n(a.cost))}</td>
                          <td className="py-1 text-right pl-3">{a.useful_life_years}</td>
                          <td className="py-1 text-right pl-3 whitespace-nowrap">{fmt(n(a.afa_year))}</td>
                          <td className="py-1 text-right pl-3 whitespace-nowrap">{fmt(n(a.book_value_end))}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </Disclosure>
              )}

              {/* Foreign-currency receipts converted at the rate of their date */}
              {report.converted.length > 0 && (
                <Disclosure title={t("dashboard.eur_converted")} count={report.converted.length}>
                  <table className="w-full border-collapse text-[11px] font-mono">
                    <thead>
                      <tr className="border-b-2 border-black text-black/70">
                        <th className="pb-1 text-left font-bold">{t("dashboard.eur_converted_receipt")}</th>
                        <th className="pb-1 text-right font-bold pl-3">{t("dashboard.eur_converted_original")}</th>
                        <th className="pb-1 text-right font-bold pl-3">{t("dashboard.eur_converted_rate")}</th>
                        <th className="pb-1 text-right font-bold pl-3">EUR</th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.converted.map((c, i) => (
                        <tr key={`${c.receipt_id}-${i}`} className="border-b border-amber-100 text-black">
                          <td className="py-1">{c.date} · {c.vendor ?? "—"}</td>
                          <td className="py-1 text-right pl-3 whitespace-nowrap">{fmt(n(c.amount), c.currency)}</td>
                          <td className="py-1 text-right pl-3 whitespace-nowrap">{c.rate}</td>
                          <td className="py-1 text-right pl-3 whitespace-nowrap">{fmt(n(c.amount_eur))}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </Disclosure>
              )}

              {/* Excluded receipts */}
              {report.excluded.length > 0 && (
                <Disclosure title={t("dashboard.eur_excluded")} count={report.excluded.length}>
                  <div className="flex flex-col gap-3">
                    {Object.entries(excludedByReason).map(([reason, items]) => (
                      <div key={reason} className="flex flex-col gap-1">
                        <span className="text-[10px] font-black uppercase tracking-wider text-black">
                          {t(`dashboard.eur_excl_${reason}`, { defaultValue: reason })}
                        </span>
                        <table className="w-full border-collapse text-[11px] font-mono">
                          <tbody>
                            {items.map((x, i) => (
                              <tr key={`${x.receipt_id}-${i}`} className="border-b border-amber-100 text-black/70">
                                <td className="py-1">{x.date ?? "—"} · {x.vendor ?? "—"}</td>
                                <td className="py-1 text-right whitespace-nowrap">{fmt(n(x.amount), x.currency || "EUR")}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ))}
                  </div>
                </Disclosure>
              )}
            </>
          )}

          {/* Disclaimer */}
          <div className="flex items-start gap-2 bg-white border border-amber-300 rounded p-3">
            <IconInfo className="w-3.5 h-3.5 text-black shrink-0 mt-0.5" />
            <span className="text-[10px] text-black/70 leading-relaxed">{t("dashboard.eur_disclaimer")}</span>
          </div>
        </div>
      )}
    </div>
  );
}
