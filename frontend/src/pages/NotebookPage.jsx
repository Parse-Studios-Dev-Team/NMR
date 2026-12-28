import { Box, Card, CardContent, Typography } from "@mui/material";
import { Link, Navigate, useParams } from "react-router-dom";
import useSWR from "swr";
import { canSeeNotebook } from "../auth/roles.js";
import { diagramForSlug } from "../notebook/diagrams.js";
import TopicArchitectureDiagram from "../notebook/TopicArchitectureDiagram.jsx";
import { topicBySlug, topics } from "../notebook/topics.js";
import { NMR } from "../theme.js";
import { swrAuthFetcher } from "../utils/apiClient.js";

function Section({ title, items }) {
  return (
    <Box>
      <Typography variant="overline">{title}</Typography>
      <Box component="ul" sx={{ m: 0, pl: 2.5, display: "grid", gap: 1 }}>
        {items.map((item) => (
          <Typography key={item} component="li" variant="body2">
            {item}
          </Typography>
        ))}
      </Box>
    </Box>
  );
}

export default function NotebookPage() {
  const { slug } = useParams();
  const { data: me } = useSWR("/api/auth/me", swrAuthFetcher);
  if (!me) {
    return <Typography>Loading notebook…</Typography>;
  }
  if (!canSeeNotebook(me.role)) {
    return <Navigate to="/" replace />;
  }
  const topic = slug ? topicBySlug(slug) : null;
  if (slug && !topic) {
    return <Navigate to="/notebook" replace />;
  }
  const diagram = topic ? diagramForSlug(topic.slug) : null;

  return (
    <Box className="nmr-ink-cards" sx={{ display: "grid", gap: 2 }}>
      <Typography variant="h5" component="h1">
        Notebook
      </Typography>
      <Typography variant="body2" sx={{ color: "var(--nmr-muted)" }}>
        Architect notes. Household users never see this. Four screens stay the product.
      </Typography>
      {topic ? (
        <Card>
          <CardContent sx={{ display: "grid", gap: 2 }}>
            <Typography
              component={Link}
              to="/notebook"
              sx={{ color: "var(--nmr-link)", width: "fit-content", fontWeight: 600 }}
            >
              ← All topics
            </Typography>
            <Box sx={{ width: "fit-content" }}>
              <Typography variant="h5" component="h2">
                {topic.title}
              </Typography>
              <Box sx={{ height: "4px", bgcolor: NMR.yellow, width: "100%", mt: "6px" }} />
            </Box>
            <Typography>{topic.summary}</Typography>
            {diagram ? <TopicArchitectureDiagram diagram={diagram} /> : null}
            <Section title="Why this arch" items={topic.why} />
            <Section title="How it works" items={topic.how} />
            <Section title="Invariants" items={topic.invariants} />
            <Section title="Code pointers" items={topic.code} />
          </CardContent>
        </Card>
      ) : (
        <Box sx={{ display: "grid", gap: 1.5 }}>
          {topics.map((item) => (
            <Card key={item.slug}>
              <CardContent>
                <Typography
                  component={Link}
                  to={`/notebook/${item.slug}`}
                  sx={{ color: "var(--nmr-ink)", fontWeight: 600, display: "inline-block" }}
                >
                  {item.title}
                </Typography>
                <Typography variant="body2" sx={{ color: "var(--nmr-muted)" }}>
                  {item.summary}
                </Typography>
              </CardContent>
            </Card>
          ))}
        </Box>
      )}
    </Box>
  );
}
