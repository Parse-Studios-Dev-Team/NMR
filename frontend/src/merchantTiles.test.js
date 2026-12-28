import { matchMerchantTile } from "./merchantTiles.js";

function norm(value) {
  return String(value ?? "")
    .trim()
    .replace(/\s+/g, " ")
    .toUpperCase();
}

test("an alias match uses the 32px tile and the longest alias wins", () => {
  const prime = matchMerchantTile("  AMAZON   PRIME*1A2B3  ", "Household");
  const marketplace = matchMerchantTile("Amazon Marketplace", "Household");
  const supercharger = matchMerchantTile("Tesla Supercharger Orlando", "Vehicle");

  expect(prime.kind).toBe("merchant");
  expect(prime.slug).toBe("amazon");
  expect(norm(prime.matchedAlias)).toBe("AMAZON PRIME");
  expect(prime.matchedAlias.length).toBeGreaterThan("Amazon".length);
  expect(prime.src).toBe("/merchant-tiles/32/amazon.png");
  expect(prime.srcSet).toContain("/merchant-tiles/32/amazon.png 32w");
  expect(prime.srcSet).toContain("/merchant-tiles/64/amazon.png 64w");
  expect(prime.alt).toBe("Amazon");

  expect(marketplace.slug).toBe("amazon");
  expect(norm(marketplace.matchedAlias)).toBe("AMAZON MARKETPLACE");
  expect(norm(marketplace.matchedAlias).length).toBeGreaterThan("AMAZON".length);

  expect(supercharger.slug).toBe("tesla-supercharger");
  expect(norm(supercharger.matchedAlias)).toBe("TESLA SUPERCHARGER");
  expect(supercharger.src).toBe("/merchant-tiles/32/tesla-supercharger.png");
  expect(supercharger.alt).toBe("Tesla Supercharger");
});

test("BP/Circle K matches circle-k and a bare BP matches bp", () => {
  const circle = matchMerchantTile("BP/Circle K #123", "Vehicle");
  const spaced = matchMerchantTile("BP / Circle K", "Vehicle");
  const bp = matchMerchantTile("BP #9981", "Fuel");

  expect(circle.slug).toBe("circle-k");
  expect(norm(circle.matchedAlias).replace(/\s+/g, "")).toBe("BP/CIRCLEK");
  expect(circle.src).toBe("/merchant-tiles/32/circle-k.png");
  expect(circle.alt).toBe("Circle K");

  expect(spaced.slug).toBe("circle-k");
  expect(norm(spaced.matchedAlias)).toBe("BP / CIRCLE K");

  expect(bp.slug).toBe("bp");
  expect(bp.src).toBe("/merchant-tiles/32/bp.png");
  expect(bp.alt).toBe("BP");
});

test("iCloud+ and AppleCare+ match the apple tile", () => {
  const icloud = matchMerchantTile("iCloud+", "Entertainment");
  const care = matchMerchantTile("AppleCare+", "Fees");
  const bill = matchMerchantTile("APPLE.COM/BILL", "Subscription");

  expect(icloud.slug).toBe("apple");
  expect(norm(icloud.matchedAlias)).toBe("ICLOUD+");
  expect(icloud.src).toBe("/merchant-tiles/32/apple.png");
  expect(icloud.alt).toBe("Apple");

  expect(care.slug).toBe("apple");
  expect(norm(care.matchedAlias)).toBe("APPLECARE+");
  expect(care.alt).toBe("Apple");

  expect(bill.slug).toBe("apple");
  expect(norm(bill.matchedAlias)).toBe("APPLE.COM");
});

test("ATM variants match the named merchant tile", () => {
  expect(matchMerchantTile("Acme Bank ATM", "Cash").slug).toBe("bank-of-america");
  expect(matchMerchantTile("ACME BANK ATM #123", "Cash").src).toBe(
    "/merchant-tiles/32/bank-of-america.png",
  );
  expect(matchMerchantTile("CASH ATM", "Cash").slug).toBe("cash-atm");
});

test("a payee with no alias uses the generic tile for the row category", () => {
  const dining = matchMerchantTile("Corner Bistro", "Dining");
  expect(dining.kind).toBe("generic");
  expect(dining.matchedAlias).toBeNull();
  expect(dining.slug).toBe("dining");
  expect(dining.src).toBe("/merchant-tiles/generic/32/dining.png");
  expect(dining.srcSet).toContain("/merchant-tiles/generic/64/dining.png 64w");
  expect(dining.alt).toBe("Dining");

  expect(matchMerchantTile("Shell", "fuel").slug).toBe("fuel");
  expect(matchMerchantTile("Shell", "fuel").src).toBe("/merchant-tiles/generic/32/fuel.png");
  expect(matchMerchantTile("City Water", "Utilities").slug).toBe("utilities");
  expect(matchMerchantTile("Landlord", "Rent/Housing").slug).toBe("rent-housing");
  expect(matchMerchantTile("Paycheck", "Income").slug).toBe("payroll-income");
  expect(matchMerchantTile("Paycheck", "Payroll/Income").src).toBe(
    "/merchant-tiles/generic/32/payroll-income.png",
  );
  expect(matchMerchantTile("Venmo friend", "Person-to-person").slug).toBe("person-to-person");
  expect(matchMerchantTile("Withdrawal", "Cash/ATM").slug).toBe("cash-atm");
  expect(matchMerchantTile("Neighborhood salon", "Haircut").slug).toBe("haircut");
  expect(matchMerchantTile("Clinic visit", "Medical").slug).toBe("medical");
  expect(matchMerchantTile("Monthly app", "Subscription").slug).toBe("subscription");
  expect(matchMerchantTile("Service charge", "Fees").slug).toBe("fees");
  expect(matchMerchantTile("Move to savings", "Transfer").slug).toBe("transfer");
  expect(matchMerchantTile("Grocer down the street", "Groceries").slug).toBe("groceries");

  const fee = matchMerchantTile("ATM FEE", "Fees");
  expect(fee.slug).toBe("fees");
  expect(fee.src).toBe("/merchant-tiles/generic/32/fees.png");
});

test("Vehicle Entertainment and Health use an existing generic tile", () => {
  const vehicle = matchMerchantTile("Shell", "Vehicle");
  expect(vehicle.kind).toBe("generic");
  expect(vehicle.slug).toBe("fuel");
  expect(vehicle.src).toBe("/merchant-tiles/generic/32/fuel.png");
  expect(vehicle.alt).toBe("Fuel");

  const show = matchMerchantTile("Netflix", "Entertainment");
  expect(show.kind).toBe("generic");
  expect(show.slug).toBe("subscription");
  expect(show.src).toBe("/merchant-tiles/generic/32/subscription.png");

  const clinic = matchMerchantTile("Neighborhood clinic", "Health");
  expect(clinic.kind).toBe("generic");
  expect(clinic.slug).toBe("medical");
  expect(clinic.src).toBe("/merchant-tiles/generic/32/medical.png");

  const household = matchMerchantTile("Corner shop", "Household");
  expect(household.slug).toBe("other");
  expect(household.src).toBe("/merchant-tiles/generic/32/other.png");
});

test("an unknown category falls back to the other tile", () => {
  const mystery = matchMerchantTile("Mystery Vendor", "Not a category");
  expect(mystery.kind).toBe("generic");
  expect(mystery.slug).toBe("other");
  expect(mystery.src).toBe("/merchant-tiles/generic/32/other.png");
  expect(mystery.alt).toBe("Other");

  expect(matchMerchantTile("Mystery Vendor", "").slug).toBe("other");
  expect(matchMerchantTile("Mystery Vendor", null).slug).toBe("other");
  expect(matchMerchantTile("", "Not a category").slug).toBe("other");
});

test("NMR category names use the existing generic tile", () => {
  expect(matchMerchantTile("Neighborhood Shop", "Subscriptions")).toMatchObject({
    kind: "generic",
    slug: "subscription",
    src: "/merchant-tiles/generic/32/subscription.png",
  });
  expect(matchMerchantTile("Neighborhood Shop", "Medication")).toMatchObject({
    kind: "generic",
    slug: "medical",
    src: "/merchant-tiles/generic/32/medical.png",
  });
  expect(matchMerchantTile("Neighborhood Shop", "Healthcare")).toMatchObject({
    kind: "generic",
    slug: "medical",
    src: "/merchant-tiles/generic/32/medical.png",
  });
  expect(matchMerchantTile("Neighborhood Shop", "Bank Fees").slug).toBe(
    matchMerchantTile("Neighborhood Shop", "bank fee").slug,
  );
  expect(matchMerchantTile("Neighborhood Shop", "Bank Fees")).toMatchObject({
    kind: "generic",
    slug: "fees",
    src: "/merchant-tiles/generic/32/fees.png",
  });
});

test("synthetic auto and loan merchants use generic tile files", () => {
  const auto = matchMerchantTile("Acme Auto", "Vehicle");
  const loan = matchMerchantTile("Acme Loan", "Debt");

  expect(auto.slug).toBe("acme-auto");
  expect(auto.src).toBe("/merchant-tiles/32/acme-auto.png");
  expect(auto.srcSet).toContain("/merchant-tiles/64/acme-auto.png 64w");
  expect(loan.slug).toBe("acme-loan");
  expect(loan.src).toBe("/merchant-tiles/32/acme-loan.png");
  expect(loan.srcSet).toContain("/merchant-tiles/64/acme-loan.png 64w");
});

test("matching stays local and does not fetch", () => {
  const fetchSpy = vi.spyOn(globalThis, "fetch");
  const tile = matchMerchantTile("Publix", "Groceries");
  expect(tile.slug).toBe("publix");
  expect(tile.src).toBe("/merchant-tiles/32/publix.png");
  expect(fetchSpy).not.toHaveBeenCalled();
});
