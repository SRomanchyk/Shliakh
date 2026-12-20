import Link from "next/link";
import Logo from "@/components/Logo";
import { company, order, orderProgress, point, tripsOf, type TripStatus } from "@/data/platform";

const audiences = [
  {
    role: "Замовник",
    lead: "Замовляєте перевезення будь-якого обсягу і бачите кожну машину на карті.",
    points: [
      "Одне замовлення на 300 т — платформа ділить його на рейси й перевізників",
      "Лише акредитовані перевізники з перевіреними машинами й водіями",
      "Оплата резервується і йде перевізнику після підтвердженого вивантаження",
    ],
    href: "/customer",
    cta: "Увійти як замовник",
  },
  {
    role: "Перевізник",
    lead: "Реєструєте тягачі, причепи й водіїв один раз і берете рейси з гарантованою оплатою.",
    points: [
      "Беріть частину великого замовлення: стільки рейсів, скільки маєте машин",
      "Документи на ТЗ і посвідчення водіїв перевіряються один раз",
      "Рейтинг і історія рейсів працюють на вашу репутацію",
    ],
    href: null,
    cta: "Увійти як перевізник",
  },
  {
    role: "Вантажовідправник",
    lead: "Знаєте, які машини приїдуть на завантаження, коли і з яким водієм.",
    points: [
      "Список машин на сьогодні: тягач, причіп, водій, номер ТТН",
      "Фото талонів зважування й е-ТТН замість паперу",
      "Черга на рампи без дзвінків водіям",
    ],
    href: null,
    cta: "Увійти як вантажовідправник",
  },
  {
    role: "Вантажоодержувач",
    lead: "Бачите час прибуття кожної машини і плануєте приймання заздалегідь.",
    points: [
      "Карта й ETA машин, що їдуть до вас",
      "Фактична вага й недостача по кожній ТТН",
      "Підпис е-ТТН і акта одразу після вивантаження",
    ],
    href: null,
    cta: "Увійти як вантажоодержувач",
  },
];

const steps = [
  { title: "Замовлення на обсяг", text: "Замовник вказує вантаж, обсяг, точки завантаження й вивантаження зі списку, період і вантажовідправника та вантажоодержувача." },
  { title: "Перевізники беруть рейси", text: "Акредитовані перевізники пропонують ціну й кількість рейсів. Замовлення можна розділити між кількома." },
  { title: "Договір і ТТН на кожен рейс", text: "Договір-заявка підписується КЕП. На кожен рейс — своя е-ТТН з тягачем, причепом і водієм." },
  { title: "Трекінг для всіх учасників", text: "Замовник, відправник і отримувач бачать машину на карті й час прибуття. Водій веде рейс у застосунку." },
  { title: "Приймання за вагою й оплата", text: "Вага з талонів зважування, акт у ЕДО, оплата перевізнику з резерву. Вантаж застрахований." },
];

const trust = [
  { title: "Акредитація учасників", text: "Вхід через КЕП, перевірка в ЄДР, санкціях і судах. У перевізника — свідоцтва про реєстрацію ТЗ, право власності, посвідчення водіїв." },
  { title: "Гарантована оплата", text: "Гроші замовника резервуються в банку-партнері і йдуть перевізнику лише після вивантаження." },
  { title: "Страхування вантажу", text: "Кожен рейс автоматично застрахований на вартість вантажу." },
  { title: "Документи в ЕДО", text: "Договір-заявка, е-ТТН, рахунок і акт формуються з даних і підписуються через Вчасно." },
];

const chip: Record<TripStatus, string> = {
  "Доставлено": "bg-teal-600",
  "Розвантаження": "bg-teal-400",
  "В дорозі": "bg-teal-300",
  "Завантаження": "bg-amber-300",
  "Заплановано": "bg-white/15 border border-white/30",
};

function OrderShowcase() {
  const o = order("1042");
  const p = orderProgress(o);
  const list = tripsOf(o.id);
  return (
    <div className="rounded-3xl border border-white/15 bg-white/5 p-6 text-white">
      <div className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-300">Замовлення №{o.id} · приклад</div>
      <div className="mt-2 text-2xl font-bold">{o.totalT} т кукурудзи = {p.plannedTrips} рейсів</div>
      <div className="mt-1 text-sm text-neutral-300">
        {point(o.loadingPointId).name} → {point(o.unloadingPointId).name}
      </div>
      <div className="mt-5 flex items-baseline justify-between text-sm">
        <span>Доставлено за вагою</span>
        <span className="font-bold">{p.deliveredT.toLocaleString("uk-UA")} з {o.totalT} т · {p.pct}%</span>
      </div>
      <div className="mt-2 h-3 overflow-hidden rounded-full bg-white/10" role="img" aria-label={`Виконано ${p.pct}%`}>
        <div className="h-full rounded-full bg-teal-400" style={{ width: `${p.pct}%` }} />
      </div>
      <ul className="mt-5 grid grid-cols-6 gap-2" aria-label="Рейси замовлення">
        {list.map((t) => (
          <li key={t.id} title={`${t.ttn}: ${t.status}`} className={`h-9 rounded-md ${chip[t.status]}`}>
            <span className="sr-only">{t.ttn}: {t.status}</span>
          </li>
        ))}
      </ul>
      <div className="mt-4 flex flex-wrap gap-x-4 gap-y-1 text-xs text-neutral-300">
        <span className="flex items-center gap-1.5"><i className="size-3 rounded-sm bg-teal-600" />доставлено</span>
        <span className="flex items-center gap-1.5"><i className="size-3 rounded-sm bg-teal-300" />у дорозі / розвантаження</span>
        <span className="flex items-center gap-1.5"><i className="size-3 rounded-sm bg-amber-300" />завантаження</span>
        <span className="flex items-center gap-1.5"><i className="size-3 rounded-sm border border-white/30" />заплановано</span>
      </div>
      <div className="mt-5 border-t border-white/10 pt-4 text-sm text-neutral-300">
        Перевізники: {o.allocations.map((a) => `${company(a.carrierId).name} — ${a.trips} рейсів`).join(", ")}
      </div>
    </div>
  );
}

export default function HomePage() {
  return (
    <div className="min-h-screen bg-white text-neutral-900">
      <header className="bg-neutral-900">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-5 py-4">
          <Link href="/" aria-label="Шлях — на головну"><Logo /></Link>
          <nav aria-label="Головне меню" className="flex flex-wrap items-center gap-1 text-sm font-semibold text-neutral-200">
            <a href="#how" className="rounded-lg px-3 py-2 hover:bg-white/10">Як це працює</a>
            <a href="#who" className="rounded-lg px-3 py-2 hover:bg-white/10">Для кого</a>
            <a href="#trust" className="rounded-lg px-3 py-2 hover:bg-white/10">Гарантії</a>
            <a href="#who" className="ml-2 inline-flex min-h-10 items-center rounded-full bg-teal-400 px-4 text-neutral-900 hover:bg-teal-300">Увійти</a>
          </nav>
        </div>
      </header>

      <section className="bg-neutral-900 pb-20 text-white">
        <div className="mx-auto grid max-w-6xl items-center gap-10 px-5 pt-12 lg:grid-cols-[1.1fr_1fr]">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-300">Платформа прямих вантажоперевезень</p>
            <h1 className="mt-3 text-4xl font-extrabold leading-tight tracking-tight md:text-5xl">
              Перевезення напряму, <span className="bg-teal-400 px-2 text-neutral-900">з гарантією</span> платформи
            </h1>
            <p className="mt-5 max-w-xl text-lg text-neutral-300">
              Замовник, перевізник, вантажовідправник і вантажоодержувач працюють в одному місці: перевірені учасники,
              договір і е-ТТН на кожен рейс, машина на карті, оплата після вивантаження.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <a href="#who" className="inline-flex min-h-12 items-center rounded-full bg-teal-400 px-6 font-semibold text-neutral-900 hover:bg-teal-300">
                Спробувати демо
              </a>
              <a href="#how" className="inline-flex min-h-12 items-center rounded-full border border-white/40 px-6 font-semibold hover:bg-white/10">
                Як це працює
              </a>
            </div>
          </div>
          <OrderShowcase />
        </div>
      </section>

      <section id="who" className="mx-auto max-w-6xl scroll-mt-4 px-5 py-20">
        <p className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-700">Для кого</p>
        <h2 className="mt-2 text-3xl font-extrabold tracking-tight">Кожен учасник бачить своє</h2>
        <p className="mt-3 max-w-2xl text-neutral-600">Оберіть роль, щоб увійти в демо-кабінет. Пароль не потрібен: дані вигадані.</p>
        <ul className="mt-10 grid gap-5 md:grid-cols-2">
          {audiences.map((a) => (
            <li key={a.role} className="flex flex-col rounded-2xl border border-neutral-200 p-6">
              <h3 className="text-xl font-bold">{a.role}</h3>
              <p className="mt-2 text-neutral-700">{a.lead}</p>
              <ul className="mt-4 flex flex-col gap-2 text-sm text-neutral-700">
                {a.points.map((pt) => (
                  <li key={pt} className="flex gap-2">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#0f766e" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="mt-0.5 shrink-0">
                      <path d="m5 12 5 5 9-10" />
                    </svg>
                    {pt}
                  </li>
                ))}
              </ul>
              <div className="mt-6 pt-2">
                {a.href ? (
                  <Link href={a.href} className="inline-flex min-h-11 items-center rounded-full bg-neutral-900 px-5 font-semibold text-white hover:bg-neutral-700">
                    {a.cta} →
                  </Link>
                ) : (
                  <span aria-disabled="true" className="inline-flex min-h-11 cursor-not-allowed items-center gap-2 rounded-full border border-neutral-300 px-5 font-semibold text-neutral-500">
                    {a.cta}
                    <span className="rounded-full bg-neutral-100 px-2 py-0.5 text-xs font-medium text-neutral-600">у розробці</span>
                  </span>
                )}
              </div>
            </li>
          ))}
        </ul>
      </section>

      <section id="how" className="scroll-mt-4 bg-neutral-50 py-20">
        <div className="mx-auto max-w-6xl px-5">
          <p className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-700">Як це працює</p>
          <h2 className="mt-2 text-3xl font-extrabold tracking-tight">Від замовлення до оплати без дзвінків</h2>
          <ol className="mt-10 grid gap-5 md:grid-cols-2 lg:grid-cols-5">
            {steps.map((s, i) => (
              <li key={s.title} className="rounded-2xl border border-neutral-200 bg-white p-5">
                <span className="flex size-9 items-center justify-center rounded-full bg-neutral-900 font-bold text-teal-300">{i + 1}</span>
                <h3 className="mt-4 font-bold">{s.title}</h3>
                <p className="mt-2 text-sm text-neutral-600">{s.text}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section id="trust" className="mx-auto max-w-6xl scroll-mt-4 px-5 py-20">
        <p className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-700">Гарантії</p>
        <h2 className="mt-2 text-3xl font-extrabold tracking-tight">Платформа відповідає за безпеку угоди</h2>
        <ul className="mt-10 grid gap-5 md:grid-cols-2 lg:grid-cols-4">
          {trust.map((t) => (
            <li key={t.title} className="rounded-2xl bg-teal-50 p-5">
              <h3 className="font-bold">{t.title}</h3>
              <p className="mt-2 text-sm text-neutral-700">{t.text}</p>
            </li>
          ))}
        </ul>
      </section>

      <footer className="bg-neutral-900 py-8 text-sm text-neutral-400">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-5">
          <Logo subtitle={false} />
          <span>Прототип · усі компанії, номери й дані демонстраційні</span>
        </div>
      </footer>
    </div>
  );
}
