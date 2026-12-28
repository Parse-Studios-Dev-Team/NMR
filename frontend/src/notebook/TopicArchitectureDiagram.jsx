import { Box, Typography } from "@mui/material";
import { DRAWER_HAIRLINE } from "../components/Drawer.jsx";
import { NMR } from "../theme.js";

const ACCENT = {
  pink: NMR.pink,
  yellow: NMR.yellow,
  teal: NMR.teal,
  navy: "var(--nmr-ink)",
};

export function accentColor(name) {
  return ACCENT[name] ?? NMR.ink;
}

function FlowBox({ title, text, accent }) {
  return (
    <Box
      data-testid={`diagram-flow-${title}`}
      className="nmr-paper-box nmr-diagram-box"
      sx={{
        flex: "1 1 140px",
        minWidth: 0,
        minHeight: 88,
        bgcolor: NMR.paper,
        borderTop: `1px solid ${DRAWER_HAIRLINE}`,
        borderRight: `1px solid ${DRAWER_HAIRLINE}`,
        borderBottom: `1px solid ${DRAWER_HAIRLINE}`,
        borderLeft: `6px solid ${accentColor(accent)}`,
        borderRadius: "10px",
        px: 2,
        py: 1.5,
      }}
    >
      <Typography sx={{ fontWeight: 700, color: "var(--nmr-ink)", fontSize: 14, lineHeight: "20px" }}>
        {title}
      </Typography>
      <Typography variant="body2" sx={{ color: "var(--nmr-muted)" }}>
        {text}
      </Typography>
    </Box>
  );
}

function FlowArrow() {
  return (
    <Typography
      aria-hidden
      sx={{
        color: "var(--nmr-ink)",
        fontWeight: 700,
        alignSelf: "center",
        fontSize: 18,
        lineHeight: 1,
        transform: { xs: "rotate(90deg)", md: "none" },
      }}
    >
      →
    </Typography>
  );
}

function ExampleCard({ example }) {
  return (
    <Box
      data-testid={`diagram-example-${example.id}`}
      className="nmr-paper-box nmr-diagram-box"
      sx={{
        bgcolor: NMR.paper,
        border: `1px solid ${DRAWER_HAIRLINE}`,
        borderRadius: "10px",
        p: 1.5,
        display: "grid",
        gap: 1,
      }}
    >
      {example.steps.map((step, index) => (
        <Typography key={step} variant="body2" sx={{ color: "var(--nmr-ink)" }}>
          <Box component="span" sx={{ fontWeight: 700, mr: 0.75 }}>
            {index + 1}.
          </Box>
          {step}
        </Typography>
      ))}
      <Box
        data-testid={`diagram-example-bar-${example.id}`}
        sx={{
          height: 4,
          bgcolor: accentColor(example.accent),
          borderRadius: 1,
          mt: 0.5,
        }}
      />
    </Box>
  );
}

export default function TopicArchitectureDiagram({ diagram }) {
  return (
    <Box data-testid="topic-architecture-diagram" sx={{ display: "grid", gap: 2.5 }}>
      <Box>
        <Typography variant="overline">How it fits together</Typography>
        <Box
          sx={{
            display: "flex",
            flexDirection: { xs: "column", md: "row" },
            alignItems: "stretch",
            gap: 1.25,
            mt: 1,
          }}
        >
          {diagram.flow.flatMap((step, index) => {
            const box = <FlowBox key={step.title} title={step.title} text={step.text} accent={step.accent} />;
            if (index === 0) {
              return [box];
            }
            return [<FlowArrow key={`arrow-${step.title}`} />, box];
          })}
        </Box>
        <Typography variant="body2" sx={{ color: "var(--nmr-ink)", mt: 1.5 }}>
          {diagram.caption}
        </Typography>
      </Box>

      <Box>
        <Typography variant="overline">Two example calls</Typography>
        <Box
          sx={{
            display: "grid",
            gridTemplateColumns: { xs: "1fr", md: "1fr 1fr" },
            gap: 1.5,
            mt: 1,
          }}
        >
          {diagram.examples.map((example) => (
            <ExampleCard key={example.id} example={example} />
          ))}
        </Box>
      </Box>

      <Box>
        <Typography variant="overline">Guardrails</Typography>
        <Box
          sx={{
            display: "grid",
            gridTemplateColumns: { xs: "1fr", md: "repeat(3, 1fr)" },
            gap: 1.25,
            mt: 1,
          }}
        >
          {diagram.guardrails.map((item) => (
            <Box
              key={item.label}
              className="nmr-paper-box nmr-diagram-box"
              sx={{
                bgcolor: NMR.paper,
                border: `1px solid ${DRAWER_HAIRLINE}`,
                borderRadius: "10px",
                px: 1.5,
                py: 1.25,
              }}
            >
              <Typography sx={{ fontWeight: 700, fontSize: 14, lineHeight: "20px" }}>{item.label}</Typography>
              <Typography variant="body2" sx={{ color: "var(--nmr-muted)" }}>
                {item.value}
              </Typography>
            </Box>
          ))}
        </Box>
      </Box>

      <Box
        data-testid="diagram-why"
        className="nmr-paper-box nmr-diagram-box"
        sx={{
          border: `2px solid ${NMR.yellow}`,
          borderRadius: "10px",
          px: 2,
          py: 1.5,
          bgcolor: NMR.surface,
        }}
      >
        <Typography sx={{ fontWeight: 600, color: "var(--nmr-ink)" }}>{diagram.why}</Typography>
      </Box>
    </Box>
  );
}
