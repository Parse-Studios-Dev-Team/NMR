import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { addUtcDays, todayIso } from "../projectionRange.js";
import { AuthProvider } from "../auth/AuthContext.jsx";
import PulsePage from "./PulsePage.jsx";
import GlobalDrawers from "../zeroChrome/GlobalDrawers.jsx";
import { RunwayProvider, useRunway } from "../zeroChrome/RunwayContext.jsx";
import { server } from "../test/server.js";
import { contrastRatio, meetsContrastAA } from "../themeModes.js";

function OpenWhatIfButton() {
  const { openDrawer } = useRunway();
  return (
    <button type="button" onClick={() => openDrawer("whatif")}>
      Open What-If
    </button>
  );
}

function renderRunway() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <AuthProvider>
        <MemoryRouter>
          <RunwayProvider>
            <PulsePage />
            <GlobalDrawers />
          </RunwayProvider>
        </MemoryRouter>
      </AuthProvider>
    </SWRConfig>,
  );
}

function seedRunwayApi({
  today,
  available = "4321.09",
  floor = "100.00",
  bills = null,
  payrollAmount = "2450.00",
  farLowBal = 40.0,
}) {
  const payday = addUtcDays(today, 11);
  const bill1 = addUtcDays(today, 2);
  const bill2 = addUtcDays(today, 5);
  const bill3 = addUtcDays(today, 10);
  const farLow = addUtcDays(today, 90);
  const plannedBills = bills || [
    { id: 1, date: bill1, day: 2, payee: "Electric Co", amount: "-142.18", status: "planned", scheduled_id: 10 },
    { id: 2, date: bill2, day: 5, payee: "Car Insurance", amount: "-128.00", status: "planned", scheduled_id: null },
    { id: 3, date: bill3, day: 10, payee: "Landlord", amount: "-1450.00", status: "planned", scheduled_id: 11 },
  ];

  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available, posted: available, projected: available }),
    ),
    http.get("/api/floor/policy", () =>
      HttpResponse.json({
        emergency_floor: "1000.00",
        cash_floor: floor,
        checking_threshold: "1500.00",
        sweep_step: "500.00",
        opening_amount: "50.00",
        opening_on: "2026-10-01",
      }),
    ),
    http.get("/api/runway", () =>
      HttpResponse.json({
        cash_floor: floor,
        payday: { next_payday: payday, ok_until_payday: true },
        payday_dates: [payday, addUtcDays(payday, 14)],
      }),
    ),
    http.get("/api/projection", ({ request }) => {
      const to = new URL(request.url).searchParams.get("to") || addUtcDays(today, 30);
      const totalDays = Math.max(
        14,
        Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86400000),
      );
      const points = Array.from({ length: totalDays + 1 }, (_, d) => {
        const dt = addUtcDays(today, d);
        let bal = Number(available);
        for (const b of plannedBills) {
          if (d >= b.day) bal += Number(b.amount);
        }
        if (d >= 11) bal += Number(payrollAmount);
        if (dt === farLow) bal = farLowBal;
        return { date: dt, projected: bal.toFixed(2) };
      });
      return HttpResponse.json({
        today,
        from: today,
        to,
        points,
        upcoming: [
          ...plannedBills.map(({ day: _day, ...rest }) => rest),
          { id: 4, date: payday, payee: "Payroll", amount: payrollAmount, status: "planned", scheduled_id: 12 },
        ],
        projected_occurrences: [],
        overdue: [],
        processing: [],
      });
    }),
  );
}

test("Runway shows Safe to spend in exact cents, whole-dollar $100 Cash Floor, real next payday, and both recurring + non-recurring bills before payday (NMR-UI-029, NMR-UI-032)", async () => {
  const today = todayIso();
  seedRunwayApi({ today });
  renderRunway();

  // 4321.09 - 142.18 - 128.00 - 1450.00 = 2600.91 -> safe = 2500.91
  const hero = await screen.findByTestId("safe-hero");
  expect(hero).toHaveTextContent("$2,500.91");
  expect(hero.querySelector(".zc-cents")).toBeNull();
  expect(screen.getByTestId("pulse-lowest")).toHaveTextContent("$2,600.91");
  expect(screen.getByTestId("pulse-lowest-sub")).toHaveTextContent("$2,500.91 above floor");
  expect(screen.getByTestId("pulse-payday-sub")).toHaveTextContent("+$2,450.00");
  expect(screen.getByTestId("hud-floor")).toHaveTextContent("$100");
  // Bills before payday includes BOTH scheduled (Electric Co + Landlord) AND non-recurring planned (Car Insurance)
  expect(screen.getByTestId("hud-bills")).toHaveTextContent("$1,720.18");
  expect(screen.getByTestId("hud-bills-count")).toHaveTextContent("3 bills scheduled");
  expect(screen.getByTestId("pulse-status")).toHaveTextContent(/on track/i);
  expect(screen.getByTestId("hero-lead")).toHaveTextContent("bottoms at $2,600.91");
});

test("Runway renders exact cents across hero, status pill, subtitle, and summary tiles for below-floor cents scenario", async () => {
  const today = todayIso();
  seedRunwayApi({
    today,
    available: "238.59",
    floor: "100.00",
    payrollAmount: "2850.75",
    bills: [
      { id: 1, date: addUtcDays(today, 2), day: 2, payee: "Electric Co", amount: "-142.18", status: "planned", scheduled_id: 10 },
      { id: 2, date: addUtcDays(today, 5), day: 5, payee: "Internet Co", amount: "-88.27", status: "planned", scheduled_id: 11 },
    ],
  });
  renderRunway();

  // 238.59 - 142.18 - 88.27 = 8.14 pre-payday low; 100.00 - 8.14 = 91.86 short
  const hero = await screen.findByTestId("safe-hero");
  expect(hero).toHaveTextContent("$0.00");
  expect(hero.querySelector(".zc-cents")).toBeNull();
  expect(screen.getByTestId("pulse-status")).toHaveAttribute("data-verdict", "below");
  expect(screen.getByTestId("pulse-status")).toHaveTextContent("Below floor · $91.86 short");
  expect(screen.getByTestId("hero-lead")).toHaveTextContent("bottoms at $8.14");
  expect(screen.getByTestId("pulse-lowest")).toHaveTextContent("$8.14");
  expect(screen.getByTestId("pulse-payday-sub")).toHaveTextContent("+$2,850.75");
  expect(screen.getByTestId("hud-floor")).toHaveTextContent("$100");
  expect(screen.getByTestId("hud-bills")).toHaveTextContent("$230.45");
});

test("Runway shows fractional Cash Floor with exact cents and Tight cushion with exact cents", async () => {
  const today = todayIso();
  seedRunwayApi({
    today,
    available: "475.77",
    floor: "125.50",
    bills: [
      { id: 1, date: addUtcDays(today, 3), day: 3, payee: "Water Utility", amount: "-230.45", status: "planned", scheduled_id: 10 },
    ],
  });
  renderRunway();

  // 475.77 - 230.45 = 245.32 low; 245.32 - 125.50 = 119.82 cushion (< 500 -> tight)
  expect(await screen.findByTestId("safe-hero")).toHaveTextContent("$119.82");
  expect(screen.getByTestId("pulse-status")).toHaveAttribute("data-verdict", "tight");
  expect(screen.getByTestId("pulse-status")).toHaveTextContent("Tight · only $119.82 of cushion at the low");
  expect(screen.getByTestId("hud-floor")).toHaveTextContent("$125.50");
  expect(screen.getByTestId("pulse-lowest")).toHaveTextContent("$245.32");
  expect(screen.getByTestId("pulse-lowest-sub")).toHaveTextContent("$119.82 above floor");
});

test("Runway horizon switcher supports 14D..1Y and syncs range-low subtitle in exact cents for horizons > 14D (NMR-UI-031)", async () => {
  const today = todayIso();
  seedRunwayApi({ today, farLowBal: 40.35 });
  const user = userEvent.setup();
  renderRunway();

  expect(await screen.findByTestId("safe-hero")).toHaveTextContent("$2,500.91");
  const btn6M = screen.getByRole("button", { name: /6-month/i });
  await user.click(btn6M);

  expect(btn6M).toHaveAttribute("aria-pressed", "true");
  expect(await screen.findByTestId("hero-lead")).toHaveTextContent(/across the 6-month view, the lowest point is \$40\.35/i);
  expect(screen.getByTestId("hero-lead")).toHaveTextContent(/below your \$100 floor/i);
});

test("What's a Cash Floor? button opens the plain-English Cash Floor side drawer with exact low and whole floor", async () => {
  const today = todayIso();
  seedRunwayApi({ today });
  const user = userEvent.setup();
  renderRunway();

  await user.click(await screen.findByRole("button", { name: /what's a cash floor/i }));
  const drawer = await screen.findByTestId("floor-info-drawer");
  expect(drawer).toHaveTextContent(/personal safety cushion/i);
  expect(drawer).toHaveTextContent(/\$100/);
  expect(drawer).toHaveTextContent("$2,600.91");
  expect(drawer).toHaveTextContent("Stays $2,500.91 above your $100 floor");
  expect(within(drawer).getByRole("button", { name: /adjust it in settings/i })).toBeInTheDocument();
});

test("Local import button opens the Local Import side drawer", async () => {
  const today = todayIso();
  seedRunwayApi({ today });
  const user = userEvent.setup();
  renderRunway();

  await user.click(await screen.findByRole("button", { name: /local import/i }));
  const drawer = await screen.findByTestId("import-drawer");
  expect(drawer).toHaveTextContent(/never links to your bank/i);
  expect(within(drawer).getByText(/drag a statement file here/i)).toBeInTheDocument();
});

test("Below floor state highlights shortfall on the hero chip and pre-payday low", async () => {
  const today = todayIso();
  seedRunwayApi({ today, available: "1600.00", floor: "100.00" });
  renderRunway();

  expect(await screen.findByTestId("pulse-status")).toHaveAttribute("data-verdict", "below");
  expect(screen.getByTestId("pulse-status")).toHaveTextContent("Below floor · $220.18 short");
  expect(screen.getByTestId("safe-hero")).toHaveTextContent("$0.00");
});

test("What-If Simulator displays before, after, and verdict delta in exact cents", async () => {
  const today = todayIso();
  seedRunwayApi({ today });
  const user = userEvent.setup();
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <AuthProvider>
        <MemoryRouter>
          <RunwayProvider>
            <OpenWhatIfButton />
            <PulsePage />
            <GlobalDrawers />
          </RunwayProvider>
        </MemoryRouter>
      </AuthProvider>
    </SWRConfig>,
  );

  expect(await screen.findByTestId("safe-hero")).toHaveTextContent("$2,500.91");
  await user.click(screen.getByRole("button", { name: /open what-if/i }));
  const drawer = await screen.findByTestId("whatif-drawer");
  expect(drawer).toHaveTextContent("$2,600.91");
  expect(drawer).toHaveTextContent("$2,450.91");
  expect(within(drawer).getByTestId("whatif-verdict")).toHaveTextContent(
    "Stays $2,350.91 above your $100 floor",
  );

  await user.click(within(drawer).getByRole("button", { name: /add this scenario/i }));
  const panel = screen.getByRole("group", { name: /active what-if scenarios/i });
  expect(panel).toHaveTextContent("Before $2,600.91");
  expect(panel).toHaveTextContent("After $2,450.91");
  expect(panel).toHaveTextContent("Stays $2,350.91 above your $100 floor");
});

test("Safe to spend warns when a scheduled bill after the 14-day chart goes negative before payday", async () => {
  const today = todayIso();
  const payday = addUtcDays(today, 20);
  const rentDay = addUtcDays(today, 16);
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "800.00", posted: "800.00", projected: "800.00" }),
    ),
    http.get("/api/floor/policy", () =>
      HttpResponse.json({
        emergency_floor: "1000.00",
        cash_floor: "100.00",
        checking_threshold: "1500.00",
        sweep_step: "500.00",
        opening_amount: "50.00",
        opening_on: "2026-10-01",
      }),
    ),
    http.get("/api/runway", () =>
      HttpResponse.json({
        cash_floor: "100.00",
        payday: { next_payday: payday, ok_until_payday: false },
        payday_dates: [payday],
      }),
    ),
    http.get("/api/projection", ({ request }) => {
      const to = new URL(request.url).searchParams.get("to") || addUtcDays(today, 30);
      const totalDays = Math.max(
        14,
        Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86400000),
      );
      const points = Array.from({ length: totalDays + 1 }, (_, d) => {
        const dt = addUtcDays(today, d);
        let bal = 800;
        if (dt >= rentDay) bal -= 1200;
        if (dt >= payday) bal += 2500;
        return { date: dt, projected: bal.toFixed(2) };
      });
      return HttpResponse.json({
        today,
        from: today,
        to,
        points,
        upcoming: [
          { id: 1, date: rentDay, payee: "Harbor Rent", amount: "-1200.00", status: "planned", scheduled_id: 11 },
          { id: 2, date: payday, payee: "Acme Payroll", amount: "2500.00", status: "planned", scheduled_id: 12, income_type: "payroll" },
        ],
        projected_occurrences: [],
        overdue: [],
        processing: [],
      });
    }),
  );
  renderRunway();

  expect(await screen.findByTestId("safe-hero")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("pulse-status")).toHaveAttribute("data-verdict", "below");
  expect(screen.getByTestId("pulse-status")).not.toHaveTextContent(/on track/i);
  expect(screen.getByTestId("pulse-lowest")).toHaveTextContent("\u2212$400.00");
});

test("5-figure hero balance renders exact cents in uniform hero typography without .zc-cents downsize", async () => {
  const today = todayIso();
  seedRunwayApi({
    today,
    available: "12445.67",
    floor: "100.00",
    bills: [],
  });
  renderRunway();

  const hero = await screen.findByTestId("safe-hero");
  expect(hero).toHaveTextContent("$12,345.67");
  expect(hero.querySelector(".zc-cents")).toBeNull();
});

function zeroChromeCss() {
  return readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../zeroChrome.css"), "utf8");
}

function cssZIndex(css, selector) {
  const start = css.indexOf(selector);
  expect(start, `missing ${selector}`).toBeGreaterThanOrEqual(0);
  const block = css.slice(start, css.indexOf("}", start));
  const match = block.match(/z-index:\s*(\d+)/);
  expect(match, `missing z-index on ${selector}`).toBeTruthy();
  return Number(match[1]);
}

test("Below floor chip and Runway tooltip pink text clear WCAG AA on their light surfaces (NMR-UI-044)", async () => {
  const today = todayIso();
  seedRunwayApi({ today, available: "1600.00", floor: "100.00" });
  renderRunway();

  const chip = await screen.findByTestId("pulse-status");
  expect(chip).toHaveAttribute("data-verdict", "below");
  expect(chip).toHaveTextContent(/Below floor/);

  const css = zeroChromeCss();
  expect(css).toMatch(/\.zc-scrub ul\s*\{[^}]*color:\s*#B81256/s);
  expect(cssZIndex(css, ".zc-scrub {")).toBeGreaterThan(cssZIndex(css, ".zc-rail {"));

  const tooltipPink = "#B81256";
  const floorPill = "#980C46";
  expect(meetsContrastAA(tooltipPink, "#FFFFFF")).toBe(true);
  expect(contrastRatio(tooltipPink, "#FFFFFF")).toBeGreaterThanOrEqual(4.5);
  expect(meetsContrastAA(floorPill, "#FDE5EE")).toBe(true);
  expect(contrastRatio(floorPill, "#FDE5EE")).toBeGreaterThanOrEqual(4.5);
  expect(meetsContrastAA("#DC1A6A", "#FDE5EE")).toBe(false);
});
