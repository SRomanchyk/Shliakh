import { withParams } from "@/lib/api";

type Params = Record<string, string | number | null | undefined>;

/**
 * Кнопка «Excel» над реєстром: файл .xlsx з тими самими фільтрами, що на екрані
 * (сервер: /api/reports/<report>/, права й суми — як на екрані).
 * Поруч маленьке посилання «CSV» — запасний формат для програм обліку (1С, M.E.Doc).
 * csvSheet — який аркуш віддати в CSV, якщо у файлі Excel їх кілька (автопарк).
 */
export default function ExcelLink({
  report,
  params = {},
  label = "Excel",
  csvSheet,
}: {
  report: string;
  params?: Params;
  label?: string;
  csvSheet?: string;
}) {
  const path = `/api/reports/${report}/`;
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <a className="btn-secondary" download href={withParams(path, params)} title="Завантажити файл Excel з поточними фільтрами">
        {label}
      </a>
      <a
        className="text-[12px] text-quiet underline hover:text-neutral-900"
        download
        href={withParams(path, { ...params, format: "csv", sheet: csvSheet })}
        title="Запасний формат CSV — для програм обліку"
      >
        CSV
      </a>
    </span>
  );
}
