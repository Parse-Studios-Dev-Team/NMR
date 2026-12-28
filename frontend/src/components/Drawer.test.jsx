import { useState } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ThemeProvider } from "@mui/material";
import theme from "../theme.js";
import Drawer, { DRAWER_MOTION_MS, DrawerField, DrawerSubmit } from "./Drawer.jsx";

function renderDrawer(props) {
  return render(
    <ThemeProvider theme={theme}>
      <Drawer title="New account" onClose={() => {}} {...props}>
        <DrawerField label="Name" value="" onChange={() => {}} placeholder="e.g. Ally Savings" required />
        <DrawerSubmit>Create account</DrawerSubmit>
      </Drawer>
    </ThemeProvider>,
  );
}

test("closed drawer is not in the document", () => {
  renderDrawer({ open: false });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.queryByText("Close")).not.toBeInTheDocument();
});

test("open drawer is a full-height paper sheet with signed chrome", () => {
  renderDrawer({ open: true, helperText: "Statements can be recorded once the account exists." });
  const dialog = screen.getByRole("dialog", { name: "New account" });
  expect(dialog).toHaveStyle({
    backgroundColor: "var(--nmr-drawer-bg)",
    boxShadow: "none",
    height: "100%",
  });
  expect(screen.getByTestId("drawer-title-block")).toHaveStyle({ width: "fit-content" });
  expect(screen.getByTestId("drawer-title-bar")).toHaveStyle({
    height: "4px",
    backgroundColor: "rgb(252, 234, 7)",
  });
  expect(screen.getByTestId("drawer-backdrop")).toHaveStyle({
    backgroundColor: "rgba(0, 9, 43, 0.27)",
  });
  expect(screen.getByText("Close")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /cancel/i })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Create account" })).toHaveStyle({
    backgroundColor: "var(--nmr-btn-bg)",
    height: "48px",
  });
  expect(screen.getByText("Statements can be recorded once the account exists.")).toBeInTheDocument();
  expect(screen.getByLabelText(/^name$/i)).toBeInTheDocument();
});

test("open drawer can show a muted subtitle under the title strike", () => {
  renderDrawer({ open: true, subtitle: "Checking · monthly" });
  expect(screen.getByTestId("drawer-subtitle")).toHaveTextContent("Checking · monthly");
  expect(screen.getByTestId("drawer-subtitle")).toHaveStyle({ color: "var(--nmr-muted)" });
});

test("title strike can be omitted for quiet drawers", () => {
  renderDrawer({ open: true, title: "Users", titleStrike: false });
  expect(screen.getByRole("dialog", { name: "Users" })).toBeInTheDocument();
  expect(screen.queryByTestId("drawer-title-bar")).not.toBeInTheDocument();
  expect(screen.getByText("Close")).toHaveStyle({ color: "var(--nmr-muted)" });
});

test("boxed field uses a quiet border instead of an underline-only control", async () => {
  const user = userEvent.setup();
  render(
    <ThemeProvider theme={theme}>
      <Drawer open title="Users" titleStrike={false} onClose={() => {}}>
        <DrawerField label="Email" type="email" value="admin@example.com" onChange={() => {}} variant="boxed" />
        <DrawerField label="Role" value="viewer" onChange={() => {}} select variant="boxed">
          <option value="viewer">viewer</option>
        </DrawerField>
      </Drawer>
    </ThemeProvider>,
  );

  const email = screen.getByLabelText(/^email$/i);
  const role = screen.getByLabelText(/^role$/i);
  expect(email).toHaveClass("nmr-drawer-field__control--boxed");
  expect(role).toHaveClass("nmr-drawer-field__control--boxed");
  expect(email).toHaveStyle({
    border: "1px solid rgba(0, 9, 43, 0.12)",
    backgroundColor: "var(--nmr-field-bg)",
  });
  expect(email).not.toHaveStyle({ borderBottom: "2px solid rgb(230, 224, 212)" });
  await user.click(email);
  expect(email).toHaveStyle({ borderColor: "rgb(253, 47, 128)" });
});

test("escape, backdrop, and Close all dismiss the drawer", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  renderDrawer({ open: true, onClose });

  await user.keyboard("{Escape}");
  expect(onClose).toHaveBeenCalledTimes(1);

  await user.click(screen.getByTestId("drawer-backdrop"));
  expect(onClose).toHaveBeenCalledTimes(2);

  await user.click(screen.getByText("Close"));
  expect(onClose).toHaveBeenCalledTimes(3);

  await user.click(screen.getByRole("dialog"));
  expect(onClose).toHaveBeenCalledTimes(3);
});

test("underline field focuses to pink and select is not a boxed shell", async () => {
  const user = userEvent.setup();
  render(
    <ThemeProvider theme={theme}>
      <Drawer open title="New account" onClose={() => {}}>
        <DrawerField label="Name" value="" onChange={() => {}} />
        <DrawerField label="Type" value="checking" onChange={() => {}} select>
          <option value="checking">Checking</option>
        </DrawerField>
      </Drawer>
    </ThemeProvider>,
  );

  const name = screen.getByLabelText(/^name$/i);
  expect(name).toHaveStyle({ borderBottomColor: "rgb(230, 224, 212)" });
  await user.click(name);
  expect(name).toHaveStyle({ borderBottomColor: "rgb(253, 47, 128)" });

  const type = screen.getByLabelText(/^type$/i);
  expect(type.tagName).toBe("SELECT");
  expect(type).toHaveStyle({ backgroundColor: "rgba(0, 0, 0, 0)" });
  const typeField = type.closest("[data-testid='drawer-field']");
  const nameField = name.closest("[data-testid='drawer-field']");
  expect(within(typeField).getByTestId("drawer-field-chevron")).toBeInTheDocument();
  expect(within(nameField).queryByTestId("drawer-field-chevron")).not.toBeInTheDocument();
});

test("field helper text is muted and sits under the control", () => {
  render(
    <ThemeProvider theme={theme}>
      <Drawer open title="Edit transaction" onClose={() => {}}>
        <DrawerField
          label="Applies to debt"
          value="7"
          onChange={() => {}}
          select
          helperText="Links this payment to the debt balance"
        >
          <option value="7">Chase Sapphire</option>
        </DrawerField>
      </Drawer>
    </ThemeProvider>,
  );

  const helper = screen.getByTestId("drawer-field-helper");
  expect(helper).toHaveTextContent("Links this payment to the debt balance");
  expect(helper).toHaveStyle({ color: "var(--nmr-muted)", fontSize: "13px" });
  expect(screen.queryByText(/leftover/i)).not.toBeInTheDocument();
});

test("every field uses the signed 18px label-to-value rhythm", () => {
  render(
    <ThemeProvider theme={theme}>
      <Drawer open title="Add user" onClose={() => {}}>
        <DrawerField label="Username" value="" onChange={() => {}} />
        <DrawerField label="Role" value="viewer" onChange={() => {}} select>
          <option value="viewer">viewer</option>
        </DrawerField>
      </Drawer>
    </ThemeProvider>,
  );

  const fields = screen.getAllByTestId("drawer-field");
  expect(fields).toHaveLength(2);
  for (const field of fields) {
    expect(field).toHaveStyle({ rowGap: "18px" });
  }
  expect(screen.getByLabelText(/^username$/i)).toHaveStyle({ height: "22px" });
  expect(screen.getByLabelText(/^role$/i)).toHaveStyle({ height: "22px" });
});

function DiscardHarness() {
  const [open, setOpen] = useState(true);
  const [name, setName] = useState("");
  return (
    <ThemeProvider theme={theme}>
      <button type="button" onClick={() => setOpen(true)}>
        New account
      </button>
      <Drawer
        open={open}
        title="New account"
        onClose={() => {
          setOpen(false);
          setName("");
        }}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
          }}
        >
          <DrawerField label="Name" value={name} onChange={(event) => setName(event.target.value)} />
          <DrawerSubmit>Create account</DrawerSubmit>
        </form>
      </Drawer>
    </ThemeProvider>
  );
}

test("dismiss discards entered values with no confirm", async () => {
  const user = userEvent.setup();
  render(<DiscardHarness />);
  await user.type(screen.getByLabelText(/^name$/i), "Temp");
  expect(screen.getByLabelText(/^name$/i)).toHaveValue("Temp");
  await user.keyboard("{Escape}");
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  await user.click(screen.getByRole("button", { name: /new account/i }));
  expect(screen.getByLabelText(/^name$/i)).toHaveValue("");
});

test("drawer has no footer cancel and one primary path", () => {
  renderDrawer({ open: true });
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).queryByRole("button", { name: /cancel/i })).not.toBeInTheDocument();
  expect(within(dialog).getAllByRole("button")).toHaveLength(2);
  expect(within(dialog).getByText("Close")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Create account" })).toBeInTheDocument();
});

test("primary submit sits in a paper footer outside the scrolling body", () => {
  renderDrawer({ open: true });
  const dialog = screen.getByRole("dialog");
  const body = screen.getByTestId("drawer-body");
  const footer = screen.getByTestId("drawer-footer");
  const submit = screen.getByRole("button", { name: "Create account" });

  expect(dialog).toHaveStyle({ overflow: "hidden", height: "100%" });
  expect(body).toHaveStyle({ overflow: "auto" });
  expect(footer).toHaveClass("nmr-drawer-footer");
  expect(footer).toContainElement(submit);
  expect(body).not.toContainElement(submit);
  expect(within(body).getByLabelText(/^name$/i)).toBeInTheDocument();
});

test("footer submit still posts the drawer form", async () => {
  const user = userEvent.setup();
  const onSubmit = vi.fn((event) => event.preventDefault());
  render(
    <ThemeProvider theme={theme}>
      <Drawer open title="New account" onClose={() => {}}>
        <form onSubmit={onSubmit}>
          <DrawerField label="Name" value="Ally" onChange={() => {}} />
          <DrawerSubmit>Create account</DrawerSubmit>
        </form>
      </Drawer>
    </ThemeProvider>,
  );

  await user.click(screen.getByRole("button", { name: "Create account" }));
  expect(onSubmit).toHaveBeenCalledTimes(1);
});

test("list drawer with no submit hides the paper footer", () => {
  render(
    <ThemeProvider theme={theme}>
      <Drawer open title="Scheduled" onClose={() => {}}>
        <p>No schedules on this account</p>
      </Drawer>
    </ThemeProvider>,
  );

  expect(screen.getByTestId("drawer-footer")).toBeEmptyDOMElement();
});

test("open drawer slides in from the right", async () => {
  renderDrawer({ open: true });
  const dialog = screen.getByTestId("nmr-drawer");
  expect(dialog).toHaveAttribute("data-state", "opening");
  await waitFor(() => {
    expect(dialog).toHaveAttribute("data-state", "open");
  });
  expect(dialog).toHaveAttribute("data-motion", "slide");
});

test("closing drawer slides out before leaving the document", () => {
  vi.useFakeTimers();
  function Harness() {
    const [open, setOpen] = useState(true);
    return (
      <ThemeProvider theme={theme}>
        <Drawer open={open} title="New account" onClose={() => setOpen(false)}>
          <DrawerSubmit>Create account</DrawerSubmit>
        </Drawer>
      </ThemeProvider>
    );
  }
  try {
    render(<Harness />);
    const dialog = screen.getByRole("dialog");
    fireEvent.click(screen.getByText("Close"));
    expect(dialog).toBeInTheDocument();
    expect(dialog).toHaveAttribute("data-state", "closing");
    expect(dialog).toHaveAttribute("aria-hidden", "true");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(DRAWER_MOTION_MS);
    });
    expect(screen.queryByTestId("nmr-drawer")).not.toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});
