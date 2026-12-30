/** Числа прописом українською — для документів (ТТН форми № 1-ТН: маса брутто й сума словами). */

const ONES_M = ["", "один", "два", "три", "чотири", "п'ять", "шість", "сім", "вісім", "дев'ять"];
const ONES_F = ["", "одна", "дві", "три", "чотири", "п'ять", "шість", "сім", "вісім", "дев'ять"];
const TEENS = ["десять", "одинадцять", "дванадцять", "тринадцять", "чотирнадцять", "п'ятнадцять", "шістнадцять",
  "сімнадцять", "вісімнадцять", "дев'ятнадцять"];
const TENS = ["", "", "двадцять", "тридцять", "сорок", "п'ятдесят", "шістдесят", "сімдесят", "вісімдесят", "дев'яносто"];
const HUNDREDS = ["", "сто", "двісті", "триста", "чотириста", "п'ятсот", "шістсот", "сімсот", "вісімсот", "дев'ятсот"];

type Gender = "m" | "f";

/** Форма слова за числом: 1 гривня, 2 гривні, 5 гривень. */
export function plural(n: number, forms: [string, string, string]): string {
  const a = Math.abs(n) % 100;
  const b = a % 10;
  if (a > 10 && a < 20) return forms[2];
  if (b === 1) return forms[0];
  if (b >= 2 && b <= 4) return forms[1];
  return forms[2];
}

function triad(n: number, gender: Gender): string[] {
  const out: string[] = [];
  const h = Math.floor(n / 100);
  const rest = n % 100;
  if (h) out.push(HUNDREDS[h]);
  if (rest >= 10 && rest < 20) out.push(TEENS[rest - 10]);
  else {
    const t = Math.floor(rest / 10);
    const o = rest % 10;
    if (t) out.push(TENS[t]);
    if (o) out.push((gender === "f" ? ONES_F : ONES_M)[o]);
  }
  return out;
}

const SCALES: { forms: [string, string, string]; gender: Gender }[] = [
  { forms: ["тисяча", "тисячі", "тисяч"], gender: "f" },
  { forms: ["мільйон", "мільйони", "мільйонів"], gender: "m" },
  { forms: ["мільярд", "мільярди", "мільярдів"], gender: "m" },
];

/** Ціле невід'ємне число прописом; gender — рід слова, що стоїть після числа (гривня — «f», кілограм — «m»). */
export function intToWords(n: number, gender: Gender = "m"): string {
  n = Math.floor(Math.abs(n));
  if (n === 0) return "нуль";
  const words: string[] = [];
  const groups: number[] = [];
  for (let x = n; x > 0; x = Math.floor(x / 1000)) groups.push(x % 1000);
  for (let i = groups.length - 1; i >= 0; i--) {
    const g = groups[i];
    if (!g) continue;
    if (i === 0) words.push(...triad(g, gender));
    else {
      const scale = SCALES[i - 1];
      words.push(...triad(g, scale.gender), plural(g, scale.forms));
    }
  }
  return words.join(" ");
}

const num = (v: string | number | null | undefined): number | null => {
  if (v == null || v === "") return null;
  const x = typeof v === "number" ? v : Number(String(v).replace(/\s/g, "").replace(",", "."));
  return Number.isFinite(x) ? x : null;
};

/** Маса прописом: «двадцять чотири тонни сімсот вісімдесят кілограмів». */
export function tonsToWords(value: string | number | null | undefined): string {
  const t = num(value);
  if (t == null) return "";
  const kgTotal = Math.round(t * 1000);
  const tons = Math.floor(kgTotal / 1000);
  const kg = kgTotal % 1000;
  const parts = [];
  if (tons || !kg) parts.push(`${intToWords(tons, "f")} ${plural(tons, ["тонна", "тонни", "тонн"])}`);
  if (kg) parts.push(`${intToWords(kg, "m")} ${plural(kg, ["кілограм", "кілограми", "кілограмів"])}`);
  return parts.join(" ");
}

/** Сума прописом: «двісті вісім тисяч сто п'ятдесят дві гривні 00 копійок». */
export function uahToWords(value: string | number | null | undefined): string {
  const v = num(value);
  if (v == null) return "";
  const cents = Math.round(v * 100);
  const uah = Math.floor(cents / 100);
  const kop = cents % 100;
  const words = `${intToWords(uah, "f")} ${plural(uah, ["гривня", "гривні", "гривень"])}`;
  return `${words.charAt(0).toUpperCase()}${words.slice(1)} ${String(kop).padStart(2, "0")} ${plural(kop, ["копійка", "копійки", "копійок"])}`;
}
