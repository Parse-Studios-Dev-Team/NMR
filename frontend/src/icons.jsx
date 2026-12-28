import {
  ArrowBendDownRight,
  ArrowDown,
  ArrowUp,
  Baby,
  Bank,
  BookOpen,
  CaretDown,
  CaretLeft,
  CaretRight,
  CalendarBlank,
  CalendarX,
  ChartLine,
  ChartPieSlice,
  Check,
  Clock,
  ClockClockwise,
  ClockCounterClockwise,
  CloudArrowDown,
  CloudSlash,
  Equals,
  FileText,
  FirstAid,
  ForkKnife,
  GasPump,
  GearSix,
  House,
  Lightning,
  List,
  Lock,
  PiggyBank,
  Receipt,
  ShoppingBag,
  SignOut,
  Tag,
  Ticket,
  Tote,
  Tray,
  Wallet,
  Warning,
  WifiHigh,
} from "@phosphor-icons/react";

export const ICON_SIZE = {
  chart: 16,
  card: 20,
  nav: 20,
  field: 16,
  default: 24,
  empty: 48,
};

export const EMPTY_INK_OPACITY = 0.2;

export const CATEGORY_ICONS = {
  groceries: ShoppingBag,
  dining: ForkKnife,
  gas: GasPump,
  kids: Baby,
  buffer: PiggyBank,
  housing: House,
  utilities: Lightning,
  health: FirstAid,
  shopping: Tote,
  entertainment: Ticket,
  unknown: Tag,
};

const NAV_ICONS = {
  home: House,
  ledger: BookOpen,
  budget: Wallet,
  runway: CalendarBlank,
  accounts: Bank,
  debts: ClockCounterClockwise,
  settings: GearSix,
  signOut: SignOut,
  menu: List,
  cashflow: ChartLine,
  spending: ChartPieSlice,
  bills: Receipt,
};

export function iconForCategory(name) {
  const key = String(name ?? "")
    .trim()
    .toLowerCase();
  return CATEGORY_ICONS[key] ?? Tag;
}

export function iconForNav(name) {
  return NAV_ICONS[name];
}

export function NmrIcon({
  icon: Icon,
  size = ICON_SIZE.default,
  testId,
  className,
  style,
  ...props
}) {
  return (
    <Icon
      size={size}
      weight="regular"
      color="currentColor"
      aria-hidden
      data-weight="regular"
      data-testid={testId}
      className={className}
      style={style}
      {...props}
    />
  );
}

export function CategoryIcon({ category, size = ICON_SIZE.card, ...props }) {
  return (
    <NmrIcon
      icon={iconForCategory(category)}
      size={size}
      testId={`category-icon-${category || "unknown"}`}
      {...props}
    />
  );
}

export function NavIcon({ name, ...props }) {
  const Icon = iconForNav(name);
  if (!Icon) {
    return null;
  }
  return <NmrIcon icon={Icon} size={ICON_SIZE.nav} testId={`nav-icon-${name}`} {...props} />;
}

export function ScheduledIcon(props) {
  return <NmrIcon icon={CalendarBlank} size={ICON_SIZE.card} testId="scheduled-icon" {...props} />;
}

export function CheckIcon(props) {
  return <NmrIcon icon={Check} size={ICON_SIZE.card} testId="check-icon" {...props} />;
}

export function LockIcon(props) {
  return <NmrIcon icon={Lock} size={ICON_SIZE.field} testId="lock-icon" {...props} />;
}

export function WalletIcon(props) {
  return <NmrIcon icon={Wallet} size={ICON_SIZE.card} testId="wallet-icon" {...props} />;
}

export function ClockIcon(props) {
  return <NmrIcon icon={Clock} size={ICON_SIZE.card} testId="clock-icon" {...props} />;
}

export function MonthFieldIcon(props) {
  return <NmrIcon icon={CalendarBlank} size={ICON_SIZE.field} testId="month-field-icon" {...props} />;
}

export function StatementIcon(props) {
  return <NmrIcon icon={FileText} size={ICON_SIZE.card} testId="statement-icon" {...props} />;
}

export function AccountsIcon(props) {
  return <NmrIcon icon={Bank} size={ICON_SIZE.card} testId="account-icon" {...props} />;
}

export function DebtsIcon(props) {
  return <NmrIcon icon={ClockCounterClockwise} size={ICON_SIZE.card} testId="debt-icon" {...props} />;
}

export function AdjustmentIcon(props) {
  return <NmrIcon icon={Tag} size={ICON_SIZE.card} testId="adjustment-icon" {...props} />;
}

export function FromLastMonthIcon(props) {
  return (
    <NmrIcon
      icon={ClockCounterClockwise}
      size={ICON_SIZE.card}
      testId="from-last-month-icon"
      {...props}
    />
  );
}

export function ToNextMonthIcon(props) {
  return (
    <NmrIcon
      icon={ClockClockwise}
      size={ICON_SIZE.card}
      testId="to-next-month-icon"
      {...props}
    />
  );
}

export function WifiIcon(props) {
  return <NmrIcon icon={WifiHigh} size={ICON_SIZE.card} testId="wifi-icon" {...props} />;
}

export function CloudArrowDownIcon(props) {
  return <NmrIcon icon={CloudArrowDown} size={ICON_SIZE.card} testId="cloud-arrow-down-icon" {...props} />;
}

export function CloudSlashIcon(props) {
  return <NmrIcon icon={CloudSlash} size={ICON_SIZE.card} testId="cloud-slash-icon" {...props} />;
}

export function CaretDownIcon(props) {
  return <NmrIcon icon={CaretDown} size={ICON_SIZE.field} testId="caret-down-icon" {...props} />;
}

export function CaretLeftIcon(props) {
  return <NmrIcon icon={CaretLeft} size={ICON_SIZE.default} testId="caret-left-icon" {...props} />;
}

export function CaretRightIcon(props) {
  return <NmrIcon icon={CaretRight} size={ICON_SIZE.default} testId="caret-right-icon" {...props} />;
}

export function WarningIcon(props) {
  return <NmrIcon icon={Warning} size={ICON_SIZE.card} testId="warning-icon" {...props} />;
}

export function CarryInIcon(props) {
  return <NmrIcon icon={ArrowBendDownRight} size={ICON_SIZE.card} testId="carry-in-icon" {...props} />;
}

export function ArrowUpIcon(props) {
  return <NmrIcon icon={ArrowUp} size={ICON_SIZE.card} testId="arrow-up-icon" {...props} />;
}

export function ArrowDownIcon(props) {
  return <NmrIcon icon={ArrowDown} size={ICON_SIZE.card} testId="arrow-down-icon" {...props} />;
}

export function EqualsIcon(props) {
  return <NmrIcon icon={Equals} size={ICON_SIZE.card} testId="equals-icon" {...props} />;
}

export function EmptyIcon({ kind = "tray", ...props }) {
  const Icon = kind === "calendar" ? CalendarX : Tray;
  return (
    <NmrIcon
      icon={Icon}
      size={ICON_SIZE.empty}
      testId={`empty-icon-${kind}`}
      className="nmr-icon--empty"
      style={{ opacity: EMPTY_INK_OPACITY }}
      {...props}
    />
  );
}
