import type { Metadata } from "next";
import Link from "next/link";
import { CheckList, CtaBand, Hero, Section } from "@/components/public/blocks";
import { fmtNum, fmtUah } from "@/lib/format";
import { FEE_PER_T, WELCOME_FREE_MONTHS } from "@/lib/tariff";

/** П-8. Тарифи: хто й скільки платить платформі (рішення 29.12.2026, docs/monetization.md). */

export const metadata: Metadata = {
  title: "Тарифи — Шлях",
  description: `Перевізники, відправники й одержувачі — безкоштовно. Замовник платить ${FEE_PER_T} грн за тонну перевезеного вантажу понад фрахт; перший місяць — без плати.`,
};

const months = WELCOME_FREE_MONTHS === 1 ? "Перший місяць" : `Перші ${WELCOME_FREE_MONTHS} місяці`;

// Приклад: рейс зерновозом на 25 т за ставкою 800 грн/т
const EX_T = 25;
const EX_RATE = 800;
const exFreight = EX_T * EX_RATE;
const exFee = EX_T * FEE_PER_T;

const PLANS = [
  {
    who: "Перевізник",
    price: "0 грн",
    note: "завжди",
    items: [
      "Доступні замовлення списком і на карті",
      "Автопарк, водії, документи рейсу",
      "Фрахт отримуєте повністю — плату платформи сплачує замовник",
    ],
  },
  {
    who: "Замовник",
    price: `${fmtNum(FEE_PER_T)} грн/т`,
    note: "понад фрахт, за вагою рейсу",
    highlight: true,
    items: [
      `${months} після першого замовлення — 0 грн/т`,
      "Публікація замовлень і пропозиції перевізників — без плати",
      "Платите лише за перевезені рейси",
    ],
  },
  {
    who: "Відправник і одержувач",
    price: "0 грн",
    note: "завжди",
    items: [
      "Машини, що їдуть до вас, і час прибуття",
      "Електронна черга й приймання за вагою",
      "Документи рейсу в кабінеті",
    ],
  },
];

const RULES = [
  `Плата — ${fmtNum(FEE_PER_T)} грн за кожну тонну вантажу в рейсі. Остаточна сума — за фактичною вагою на вивантаженні (талон зважування).`,
  "Так само рахується й тоді, коли ставка перевізнику — за рейс: плата платформи залежить від ваги, а не від суми фрахту.",
  "Замовник резервує фрахт і плату платформи до рейсу. Ставка фіксується в момент резерву: якщо тариф зміниться, зарезервовані рейси не перераховуються.",
  "На оплату простою понад норму плата платформи не нараховується.",
  "На кожен доставлений рейс платформа виставляє замовнику окремий рахунок на послуги платформи; рахунок на фрахт виставляє перевізник.",
  "Публікація замовлень, пропозиції, договір-заявка, трекінг і документи рейсу — без окремої плати.",
];

const FAQ = [
  {
    q: "Коли починається безкоштовний місяць?",
    a: `З дня, коли ваша компанія вперше опублікує замовлення. Усі рейси, оплату яких ви зарезервуєте в цей період, — без плати платформи, навіть якщо їх доставлять пізніше. Пільга видається компанії один раз.`,
  },
  {
    q: "Чи платить щось перевізник?",
    a: "Ні. Перевізник отримує ту ставку, яку запропонував, повністю. Платформа нічого не утримує з фрахту.",
  },
  {
    q: "А якщо машин не знайшлося?",
    a: "Тоді ви нічого не платите: плата платформи нараховується лише за рейси, а не за публікацію замовлення.",
  },
  {
    q: "Чи бувають індивідуальні умови?",
    a: "Так, для великих обсягів. Після реєстрації напишіть оператору платформи — індивідуальний тариф діє на погоджений період і видно у вашому кабінеті в розділі «Фінанси».",
  },
];

export default function PricingPage() {
  return (
    <>
      <Hero
        eyebrow="Тарифи"
        title="Перевізникам — безкоштовно. Замовник платить лише за перевезені тонни"
        lead={`${fmtNum(FEE_PER_T)} грн за тонну понад фрахт — без абонплати й плати за публікацію. ${months} для нового замовника — без плати платформи.`}
      >
        <Link href="/register" className="pub-btn-light">Зареєструвати компанію</Link>
        <Link href="#example" className="pub-btn-outline">Приклад розрахунку</Link>
      </Hero>

      <Section eyebrow="Хто скільки платить" title="Один тариф для всіх замовників">
        <div className="grid gap-4 md:grid-cols-3">
          {PLANS.map((p) => (
            <div key={p.who} className={`pub-card ${p.highlight ? "ring-2 ring-teal" : ""}`}>
              <h3 className="text-[17px] font-semibold">{p.who}</h3>
              <p className="mt-3 text-[30px] font-bold tracking-tight">{p.price}</p>
              <p className="text-[13px] text-neutral-600">{p.note}</p>
              <div className="mt-4">
                <CheckList items={p.items} />
              </div>
            </div>
          ))}
        </div>
      </Section>

      <Section
        id="example"
        tone="soft"
        eyebrow="Приклад"
        title="Скільки коштує рейс замовнику"
        lead={`Рейс зерновозом: ${EX_T} т пшениці, ставка перевізника ${fmtNum(EX_RATE)} грн/т.`}
      >
        <div className="pub-card max-w-xl">
          <table className="w-full text-[15px]">
            <tbody>
              <tr className="border-b border-line">
                <td className="py-2">Фрахт — перевізнику ({EX_T} т × {fmtNum(EX_RATE)} грн)</td>
                <td className="py-2 text-right whitespace-nowrap">{fmtUah(exFreight)}</td>
              </tr>
              <tr className="border-b border-line">
                <td className="py-2">Плата платформи ({EX_T} т × {fmtNum(FEE_PER_T)} грн)</td>
                <td className="py-2 text-right whitespace-nowrap">{fmtUah(exFee)}</td>
              </tr>
              <tr className="font-semibold">
                <td className="py-2">Разом замовнику</td>
                <td className="py-2 text-right whitespace-nowrap">{fmtUah(exFreight + exFee)}</td>
              </tr>
            </tbody>
          </table>
          <p className="mt-3 text-[13px] text-neutral-600">
            У безкоштовний місяць плата платформи — 0 грн, разом {fmtUah(exFreight)}.
          </p>
        </div>
      </Section>

      <Section eyebrow="Як нараховується" title="Правила розрахунку">
        <div className="max-w-3xl">
          <CheckList items={RULES} />
          <p className="mt-6 text-[13px] text-neutral-600">
            Повні умови — в <Link href="/legal/offer" className="underline">оферті платформи</Link>. Податковий статус
            оператора платформи й ПДВ у рахунку буде зазначено в оферті.
          </p>
        </div>
      </Section>

      <Section tone="soft" eyebrow="Питання" title="Часті питання">
        <div className="grid gap-4 md:grid-cols-2">
          {FAQ.map((f) => (
            <div key={f.q} className="pub-card">
              <h3 className="text-[16px] font-semibold">{f.q}</h3>
              <p className="mt-2 text-neutral-700">{f.a}</p>
            </div>
          ))}
        </div>
      </Section>

      <CtaBand
        title="Спробуйте місяць без плати платформи"
        text="Зареєструйте компанію, пройдіть акредитацію й опублікуйте перше замовлення — безкоштовний період почнеться з цього дня."
      />
    </>
  );
}
