export const SIGNIN_QUOTES = [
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

export function pickSigninQuote(random = Math.random) {
  const index = Math.min(SIGNIN_QUOTES.length - 1, Math.floor(random() * SIGNIN_QUOTES.length));
  return SIGNIN_QUOTES[index];
}
