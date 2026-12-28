import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import {
  Baby,
  Bank,
  BookOpen,
  CalendarBlank,
  CalendarX,
  ArrowDown,
  ArrowUp,
  Check,
  Clock,
  Equals,
  ClockCounterClockwise,
  FileText,
  List,
  FirstAid,
  ForkKnife,
  GasPump,
  GearSix,
  House,
  Lightning,
  PiggyBank,
  ShoppingBag,
  SignOut,
  Tag,
  Ticket,
  Tote,
  Tray,
  Wallet,
} from "@phosphor-icons/react";
import { CATEGORY_ICONS, ICON_SIZE, iconForCategory, iconForNav } from "./icons.jsx";

test("locked category map uses Phosphor Regular only and Tag for unknown", () => {
  expect(iconForCategory("Groceries")).toBe(ShoppingBag);
  expect(iconForCategory("Dining")).toBe(ForkKnife);
  expect(iconForCategory("Gas")).toBe(GasPump);
  expect(iconForCategory("Kids")).toBe(Baby);
  expect(iconForCategory("Buffer")).toBe(PiggyBank);
  expect(iconForCategory("Housing")).toBe(House);
  expect(iconForCategory("Utilities")).toBe(Lightning);
  expect(iconForCategory("Health")).toBe(FirstAid);
  expect(iconForCategory("Shopping")).toBe(Tote);
  expect(iconForCategory("Entertainment")).toBe(Ticket);
  expect(iconForCategory("unknown")).toBe(Tag);
  expect(iconForCategory("Nicotine")).toBe(Tag);
  expect(iconForCategory("")).toBe(Tag);
  expect(iconForCategory(undefined)).toBe(Tag);
  expect(Object.keys(CATEGORY_ICONS).sort()).toEqual(
    [
      "buffer",
      "dining",
      "entertainment",
      "gas",
      "groceries",
      "health",
      "housing",
      "kids",
      "shopping",
      "unknown",
      "utilities",
    ].sort(),
  );
});

test("nav icons are the signed Phosphor set", () => {
  expect(iconForNav("home")).toBe(House);
  expect(iconForNav("ledger")).toBe(BookOpen);
  expect(iconForNav("budget")).toBe(Wallet);
  expect(iconForNav("accounts")).toBe(Bank);
  expect(iconForNav("debts")).toBe(ClockCounterClockwise);
  expect(iconForNav("settings")).toBe(GearSix);
  expect(iconForNav("signOut")).toBe(SignOut);
  expect(iconForNav("menu")).toBe(List);
  expect(iconForNav("notebook")).toBeUndefined();
});

test("semantic icons stay on the signed sheet", () => {
  expect(iconForCategory("Scheduled")).toBe(Tag);
  expect(ICON_SIZE).toEqual({ chart: 16, card: 20, nav: 20, field: 16, default: 24, empty: 48 });
  expect(CalendarBlank).toBeTruthy();
  expect(Check).toBeTruthy();
  expect(Clock).toBeTruthy();
  expect(Wallet).toBeTruthy();
  expect(FileText).toBeTruthy();
  expect(Tray).toBeTruthy();
  expect(CalendarX).toBeTruthy();
  expect(ArrowUp).toBeTruthy();
  expect(ArrowDown).toBeTruthy();
  expect(Equals).toBeTruthy();
});

test("icons module does not invent a second family", () => {
  const source = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "./icons.jsx"), "utf8");
  expect(source).toMatch(/@phosphor-icons\/react/);
  expect(source).not.toMatch(/lucide|@mui\/icons|material-icons/i);
});
