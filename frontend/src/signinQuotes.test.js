import { SIGNIN_QUOTES, pickSigninQuote } from "./signinQuotes.js";

const LOCKED = [
  {
    id: "koontz",
    text: "My greatest regret in life is that I waited so long to get our first dog.",
    attribution: "Dean Koontz",
    source: "nonfiction · interview, 2023",
  },
  {
    id: "wells",
    text: "There is no remorse like the remorse of chess.",
    attribution: "H. G. Wells",
    source: "nonfiction essay · remorse, not regret",
  },
  {
    id: "sagan-druyan",
    text: "…without any disquieting tinges of guilt or regret.",
    attribution: "Carl Sagan & Ann Druyan",
    source: "Shadows of Forgotten Ancestors · 1992",
  },
  {
    id: "moore",
    text: "No burden of potential or regret. There are worse things than being nothing, my friend.",
    attribution: "Christopher Moore",
    source: "Sacré Bleu",
  },
];

const BANNED = [
  "regret lives in shadows",
  "Mark Twain",
  "Darwin",
  "Charles Darwin",
];

test("catalog is the four CEO-locked quotes in rotation order", () => {
  expect(SIGNIN_QUOTES).toEqual(LOCKED);
});

test("catalog excludes banned freestyle copy", () => {
  const blob = JSON.stringify(SIGNIN_QUOTES);
  for (const phrase of BANNED) {
    expect(blob).not.toMatch(new RegExp(phrase, "i"));
  }
});

test("pickSigninQuote uses equal-weight indexes 0 through 3", () => {
  expect(pickSigninQuote(() => 0)).toEqual(LOCKED[0]);
  expect(pickSigninQuote(() => 0.24)).toEqual(LOCKED[0]);
  expect(pickSigninQuote(() => 0.25)).toEqual(LOCKED[1]);
  expect(pickSigninQuote(() => 0.5)).toEqual(LOCKED[2]);
  expect(pickSigninQuote(() => 0.75)).toEqual(LOCKED[3]);
  expect(pickSigninQuote(() => 0.999)).toEqual(LOCKED[3]);
});
