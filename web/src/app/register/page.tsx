"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Logo from "@/components/Logo";
import { isRegistryCode, RegistryNote, useRegistryLookup } from "@/components/RegistryLookup";
import { api, ApiError } from "@/lib/api";
import { nextFromLocation } from "@/lib/nextPath";

/** П-4. Реєстрація компанії: реквізити й ролі → перший користувач (адміністратор компанії) → кабінет.
 *  Реквізити можна підтягнути з ЄДР за кодом (якщо реєстр підключено) або ввести вручну; вхід через КЕП — згодом. */

const LEGAL_FORMS = ["ТОВ", "ФОП", "ПП", "ПСП", "ФГ", "СТОВ", "АТ", "ПрАТ", "Інше"];

const ROLES = [
  { key: "is_customer", label: "Замовник", hint: "Створюєте замовлення на перевезення й обираєте перевізників" },
  { key: "is_carrier", label: "Перевізник", hint: "Маєте власні чи орендовані машини й берете рейси" },
  { key: "is_shipper", label: "Вантажовідправник", hint: "З ваших точок (елеватор, склад, тік) забирають вантаж" },
  { key: "is_consignee", label: "Вантажоодержувач", hint: "На ваші точки (порт, термінал, млин) привозять вантаж" },
] as const;

type RoleKey = (typeof ROLES)[number]["key"];

type CompanyForm = {
  legal_form: string;
  name: string;
  code: string;
  is_vat_payer: boolean;
  vat_number: string;
  legal_address: string;
  phone: string;
  email: string;
  iban: string;
} & Record<RoleKey, boolean>;

type UserForm = { last_name: string; first_name: string; email: string; phone: string; password: string };

type Errors = Record<string, string[]>;

type Registered = { ok: true; company: { id: number; name: string }; email: string; verification_sent: boolean };

function FieldError({ errors, name }: { errors: Errors; name: string }) {
  const list = errors[name];
  if (!list?.length) return null;
  return (
    <span id={`${name}-error`} className="text-[12px] text-red-700">
      {list.join(" ")}
    </span>
  );
}

function Field({ label, name, errors, hint, children }: {
  label: string;
  name: string;
  errors: Errors;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="flex flex-col gap-1">
      <span className="label">{label}</span>
      {children}
      {hint && !errors[name] && <span className="text-[12px] text-quiet">{hint}</span>}
      <FieldError errors={errors} name={name} />
    </label>
  );
}

export default function RegisterPage() {
  const router = useRouter();
  const [company, setCompany] = useState<CompanyForm>({
    legal_form: "ТОВ", name: "", code: "", is_vat_payer: false, vat_number: "", legal_address: "",
    phone: "", email: "", iban: "", is_customer: false, is_carrier: false, is_shipper: false, is_consignee: false,
  });
  const [user, setUser] = useState<UserForm>({ last_name: "", first_name: "", email: "", phone: "", password: "" });
  const [password2, setPassword2] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [general, setGeneral] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<Registered | null>(null);
  // Прийшли за посиланням на замовлення — після реєстрації повертаємо до нього (показуємо лише після реєстрації)
  const [next] = useState(nextFromLocation);

  const isFop = company.legal_form === "ФОП";
  const setC = <K extends keyof CompanyForm>(key: K, value: CompanyForm[K]) => setCompany((c) => ({ ...c, [key]: value }));
  const setU = <K extends keyof UserForm>(key: K, value: UserForm[K]) => setUser((u) => ({ ...u, [key]: value }));
  const invalid = (name: string) => (errors[name] ? { "aria-invalid": true, "aria-describedby": `${name}-error` } : {});
  const registry = useRegistryLookup();

  /** Код → реквізити з ЄДР. Підставляємо лише те, що реєстр повернув; людина може виправити. */
  async function fillFromRegistry() {
    const found = await registry.lookup(company.code);
    if (!found) return;
    setCompany((c) => ({
      ...c,
      legal_form: LEGAL_FORMS.includes(found.legal_form_code) ? found.legal_form_code : c.legal_form,
      name: found.name || c.name,
      legal_address: found.address || c.legal_address,
    }));
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const local: Errors = {};
    if (!ROLES.some((r) => company[r.key])) local["company.roles"] = ["Позначте хоча б одну роль компанії."];
    if (user.password !== password2) local["user.password2"] = ["Паролі не збігаються."];
    if (Object.keys(local).length) {
      setErrors(local);
      setGeneral("Перевірте позначені поля.");
      return;
    }
    setBusy(true);
    setErrors({});
    setGeneral(null);
    try {
      const result = await api<Registered>("auth/register", { method: "POST", body: { company, user } });
      setDone(result);
    } catch (err) {
      if (err instanceof ApiError) {
        const data = err.data as { errors?: Errors } | undefined;
        const fieldErrors = data?.errors ?? {};
        setErrors(fieldErrors);
        // Загальні помилки (без назви поля) показуємо текстом над кнопкою.
        const stray = Object.entries(fieldErrors).filter(([k]) => !k.includes(".")).flatMap(([, v]) => v);
        setGeneral(stray.length ? stray.join(" ") : data?.errors ? "Перевірте позначені поля." : err.message);
      } else {
        setGeneral("Немає зв’язку із сервером.");
      }
      setBusy(false);
    }
  }

  if (done) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-6 px-4 py-10">
        <Logo size={30} />
        <section className="sheet w-full max-w-lg text-[14px]">
          <h1 className="text-[17px] font-semibold text-plum">Компанію {done.company.name} зареєстровано</h1>
          <p className="mt-2 text-neutral-700">Ви увійшли в кабінет як керівник і адміністратор компанії.</p>
          <h2 className="mt-4 font-semibold">Що далі</h2>
          <ol className="mt-2 list-decimal space-y-1.5 pl-5 text-neutral-700">
            <li>
              {done.verification_sent ? (
                <>Підтвердьте пошту: ми надіслали лист із посиланням на <b>{done.email}</b>. </>
              ) : (
                <>Підтвердьте пошту: лист на <b>{done.email}</b> не вдалося надіслати — у кабінеті натисніть «Надіслати ще раз». </>
              )}
              Без підтвердженої пошти оператор не акредитує компанію.
            </li>
            <li>
              На сторінці «Компанія» завантажте документи для акредитації: виписку з ЄДР, статут або довіреність
              підписанта{company.is_carrier ? ", ліцензію на перевезення й поліс страхування відповідальності" : ""}.
            </li>
            <li>Поки оператор перевіряє документи, заповнюйте кабінет: {fillHint(company)}.</li>
            <li>Після акредитації компанія зможе створювати замовлення й брати рейси.</li>
          </ol>
          <div className="mt-5 flex flex-wrap gap-3">
            <button type="button" className="btn h-9 px-4" onClick={() => router.replace("/cabinet/company")}>
              Перейти до сторінки «Компанія»
            </button>
            {next && (
              <button type="button" className="btn-secondary h-9 px-4" onClick={() => router.replace(next)}>
                Повернутися до замовлення
              </button>
            )}
          </div>
        </section>
      </main>
    );
  }

  return (
    <main className="flex min-h-screen flex-col items-center gap-6 px-4 py-10">
      <Link href="/" aria-label="Шлях — на головну"><Logo size={30} /></Link>
      <form className="flex w-full max-w-3xl flex-col gap-4" onSubmit={submit} noValidate>
        <div>
          <h1 className="text-[20px] font-semibold text-plum">Реєстрація компанії</h1>
          <p className="mt-1 text-[13px] text-quiet">
            Введіть код і натисніть «Заповнити з ЄДР» — або заповніть реквізити вручну. Вхід через КЕП готуємо. Уже маєте кабінет?{" "}
            <Link href="/login">Увійти</Link>
          </p>
        </div>

        <section className="sheet flex flex-col gap-3">
          <h2 className="text-[15px] font-semibold">1. Компанія</h2>
          <div className="grid gap-3 sm:grid-cols-[140px_1fr]">
            <Field label="Форма власності" name="company.legal_form" errors={errors}>
              <select className="field h-9" value={company.legal_form} {...invalid("company.legal_form")}
                onChange={(e) => setC("legal_form", e.target.value)}>
                {LEGAL_FORMS.map((f) => <option key={f} value={f}>{f}</option>)}
              </select>
            </Field>
            <Field label={isFop ? "Прізвище, ім’я, по батькові" : "Назва"} name="company.name" errors={errors}
              hint={isFop ? undefined : "Без форми власності, напр. «Агро-Схід»"}>
              <input className="field h-9" required value={company.name} {...invalid("company.name")}
                onChange={(e) => setC("name", e.target.value)} />
            </Field>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1">
              <Field label={isFop ? "РНОКПП" : "Код ЄДРПОУ"} name="company.code" errors={errors}
                hint={registry.note ? undefined : isFop ? "10 цифр" : "8 цифр"}>
                <span className="flex gap-2">
                  <input className="field h-9 min-w-0 flex-1" required inputMode="numeric" value={company.code}
                    {...invalid("company.code")} onChange={(e) => setC("code", e.target.value)} />
                  <button type="button" className="btn-secondary h-9 shrink-0 px-3"
                    disabled={registry.busy || !isRegistryCode(company.code)} onClick={fillFromRegistry}>
                    {registry.busy ? "Шукаю…" : "Заповнити з ЄДР"}
                  </button>
                </span>
              </Field>
              <RegistryNote note={registry.note} />
            </div>
            <Field label="Юридична адреса" name="company.legal_address" errors={errors}>
              <input className="field h-9" required value={company.legal_address} {...invalid("company.legal_address")}
                onChange={(e) => setC("legal_address", e.target.value)} />
            </Field>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="flex items-center gap-2 self-end sm:h-9">
              <input type="checkbox" checked={company.is_vat_payer} onChange={(e) => setC("is_vat_payer", e.target.checked)} />
              <span>Платник ПДВ</span>
            </label>
            {company.is_vat_payer && (
              <Field label="ІПН платника ПДВ" name="company.vat_number" errors={errors} hint="12 цифр (для ФОП — 10)">
                <input className="field h-9" inputMode="numeric" value={company.vat_number} {...invalid("company.vat_number")}
                  onChange={(e) => setC("vat_number", e.target.value)} />
              </Field>
            )}
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Телефон компанії" name="company.phone" errors={errors}>
              <input className="field h-9" type="tel" value={company.phone} {...invalid("company.phone")}
                onChange={(e) => setC("phone", e.target.value)} />
            </Field>
            <Field label="E-mail компанії" name="company.email" errors={errors}>
              <input className="field h-9" type="email" value={company.email} {...invalid("company.email")}
                onChange={(e) => setC("email", e.target.value)} />
            </Field>
            <Field label="Рахунок IBAN (необов’язково)" name="company.iban" errors={errors} hint="UA і 27 цифр">
              <input className="field h-9" value={company.iban} {...invalid("company.iban")}
                onChange={(e) => setC("iban", e.target.value)} />
            </Field>
          </div>

          <fieldset className="mt-1 flex flex-col gap-2" {...invalid("company.roles")}>
            <legend className="label">Ролі компанії на платформі — можна кілька</legend>
            <div className="mt-1 grid gap-2 sm:grid-cols-2">
              {ROLES.map((r) => (
                <label key={r.key}
                  className={`flex cursor-pointer gap-2 rounded border p-2.5 ${company[r.key] ? "border-teal bg-teal-light" : "border-line"}`}>
                  <input type="checkbox" className="mt-0.5" checked={company[r.key]}
                    onChange={(e) => setC(r.key, e.target.checked)} />
                  <span>
                    <span className="block font-semibold">{r.label}</span>
                    <span className="block text-[12px] text-quiet">{r.hint}</span>
                  </span>
                </label>
              ))}
            </div>
            <FieldError errors={errors} name="company.roles" />
          </fieldset>
        </section>

        <section className="sheet flex flex-col gap-3">
          <div>
            <h2 className="text-[15px] font-semibold">2. Ви — адміністратор компанії</h2>
            <p className="mt-0.5 text-[12px] text-quiet">
              Перший користувач стає керівником і адміністратором: згодом зможе запрошувати колег.
            </p>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Прізвище" name="user.last_name" errors={errors}>
              <input className="field h-9" required autoComplete="family-name" value={user.last_name}
                {...invalid("user.last_name")} onChange={(e) => setU("last_name", e.target.value)} />
            </Field>
            <Field label="Ім’я" name="user.first_name" errors={errors}>
              <input className="field h-9" required autoComplete="given-name" value={user.first_name}
                {...invalid("user.first_name")} onChange={(e) => setU("first_name", e.target.value)} />
            </Field>
            <Field label="Ваша пошта — для входу" name="user.email" errors={errors}>
              <input className="field h-9" type="email" required autoComplete="username" value={user.email}
                {...invalid("user.email")} onChange={(e) => setU("email", e.target.value)} />
            </Field>
            <Field label="Ваш телефон" name="user.phone" errors={errors}>
              <input className="field h-9" type="tel" autoComplete="tel" value={user.phone}
                {...invalid("user.phone")} onChange={(e) => setU("phone", e.target.value)} />
            </Field>
            <Field label="Пароль" name="user.password" errors={errors} hint="Щонайменше 8 символів, не лише цифри">
              <input className="field h-9" type="password" required autoComplete="new-password" value={user.password}
                {...invalid("user.password")} onChange={(e) => setU("password", e.target.value)} />
            </Field>
            <Field label="Пароль ще раз" name="user.password2" errors={errors}>
              <input className="field h-9" type="password" required autoComplete="new-password" value={password2}
                {...invalid("user.password2")} onChange={(e) => setPassword2(e.target.value)} />
            </Field>
          </div>
        </section>

        {general && <p role="alert" className="text-[13px] text-red-700">{general}</p>}
        <div className="flex flex-wrap items-center gap-3">
          <button className="btn h-9 px-5" disabled={busy}>{busy ? "Реєструємо…" : "Зареєструвати компанію"}</button>
          <span className="text-[12px] text-quiet">
            Після реєстрації завантажте документи — до акредитації компанія заповнює кабінет, але ще не торгує.
          </span>
        </div>
        <p className="text-[12px] text-quiet">
          Реєструючись, ви погоджуєтесь з <Link href="/legal/offer">офертою платформи</Link>,{" "}
          <Link href="/legal/privacy">політикою персональних даних</Link> і{" "}
          <Link href="/legal/disputes">правилами розгляду спорів</Link>. Тексти зараз готує юрист — щойно вони будуть
          готові, ми попросимо підтвердити згоду окремо.
        </p>
      </form>
    </main>
  );
}

function fillHint(c: CompanyForm): string {
  const parts: string[] = [];
  if (c.is_carrier) parts.push("тягачі, причепи й водіїв");
  if (c.is_shipper || c.is_consignee) parts.push("точки завантаження чи вивантаження");
  if (parts.length === 0) parts.push("реквізити й контакти");
  return parts.join(", ");
}
