/*
 * React + Framer Motion "islands" for the public pages.
 *
 * Flask/Jinja still renders every page, including a plain version of each
 * island (so the page works without JavaScript and the tests can read it).
 * On load, every element with data-island="name" is handed to React, which
 * replaces the plain version with the animated one. Props come from a
 * <script type="application/json" class="island-props"> inside the element.
 *
 * Motion rules (from the landing page plan): one base curve,
 * only transform and opacity, never hide or delay a figure, and nothing
 * moves for visitors who ask for reduced motion.
 */
import React, { useRef } from "react";
import { createRoot } from "react-dom/client";
import { MotionConfig, motion, useReducedMotion, useScroll, useTransform } from "framer-motion";

const EASE = [0.22, 1, 0.36, 1];   // the base curve: weighted, decelerating into place

// ---------- Status badge: always a word and an icon ----------
const BADGES = {
  ok: ["badge-ok", "ph-check-circle", "In stock"],
  low: ["badge-low", "ph-warning", "Low"],
  out: ["badge-out", "ph-x-circle", "Out"],
};
function StockBadge({ status }) {
  const [cls, icon, label] = BADGES[status] || BADGES.ok;
  return (
    <span className={`badge ${cls} caption-3`}>
      <i className={`ph ${icon}`} aria-hidden="true" />{label}
    </span>
  );
}

// ---------- Hero: the live diagnosis card ----------
function HeroCard({ vehicle, mileage, symptoms, top3, topName, parts, note }) {
  const rise = (delay) => ({
    initial: { opacity: 0, y: 16 },
    animate: { opacity: 1, y: 0 },
    transition: { duration: 0.5, ease: EASE, delay },
  });
  return (
    <motion.div className="product-card" aria-label="Live diagnosis example"
      initial={{ opacity: 0, y: 32, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ duration: 0.7, ease: EASE }}>
      <div className="product-head">
        <span className="title-4">New diagnosis</span>
        <span className="live-tag caption-3"><span className="live-dot" aria-hidden="true" />Live model</span>
      </div>
      <motion.div className="product-vehicle" {...rise(0.15)}>
        <i className="ph ph-car-profile" aria-hidden="true" />
        <span className="body-4">{vehicle}</span>
        <span className="caption-2 muted mono">{mileage}</span>
      </motion.div>
      <ul className="chips" role="list" aria-label="Symptoms">
        {symptoms.map((name, i) => (
          <motion.li key={name} className="chip caption-1" {...rise(0.25 + i * 0.08)}>{name}</motion.li>
        ))}
      </ul>

      <p className="product-label caption-4">Most likely faults</p>
      <ol className="faults" role="list">
        {top3.map((t, i) => (
          <li key={t.name} className={`fault${i === 0 ? " is-top" : ""}`}>
            <div className="fault-row">
              <span className={i === 0 ? "body-4" : "body-6"}>{i + 1}. {t.name}</span>
              {/* The figure itself is shown at once; only its bar grows. */}
              <span className="mono body-5">{t.percent.toFixed(1)}%</span>
            </div>
            <span className="bar" aria-hidden="true">
              <motion.span className="bar-fill" style={{ originX: 0 }}
                initial={{ scaleX: 0 }} animate={{ scaleX: t.percent / 100 }}
                transition={{ duration: 0.9, ease: EASE, delay: 0.45 + i * 0.12 }} />
            </span>
          </li>
        ))}
      </ol>

      {parts.length > 0 && <>
        <p className="product-label caption-4">Parts for {topName}</p>
        <ul className="parts" role="list">
          {parts.map((p, i) => (
            <motion.li key={p.number} className="part" {...rise(0.8 + i * 0.06)}>
              <span className="part-name">
                <span className="body-5">{p.name}</span>
                <span className="caption-5 muted mono">{p.number}</span>
              </span>
              <span className="mono body-6 part-qty" title="In stock">{p.qty}</span>
              <StockBadge status={p.status} />
            </motion.li>
          ))}
        </ul>
      </>}
      <p className="product-note caption-5">{note}</p>
    </motion.div>
  );
}

// ---------- Tagline: each word lights up as the section scrolls ----------
function Word({ progress, range, children }) {
  const opacity = useTransform(progress, range, [0.3, 1]);
  return <motion.span className="word" style={{ opacity }}>{children} </motion.span>;
}

function Tagline({ lines }) {
  const ref = useRef(null);
  const reduce = useReducedMotion();
  // 0 when the text enters at 85% of the screen height, 1 when its end reaches 40%.
  const { scrollYProgress } = useScroll({ target: ref, offset: ["start 0.85", "end 0.4"] });
  const total = lines.join(" ").split(" ").length;
  let index = 0;
  return (
    <p className="tagline-text" ref={ref}>
      {lines.map((line, l) => (
        <React.Fragment key={l}>
          {line.split(" ").map((w) => {
            const i = index++;
            const range = [i / total, (i + 1) / total];
            return reduce
              ? <span key={i} className="word">{w} </span>
              : <Word key={i} progress={scrollYProgress} range={range}>{w}</Word>;
          })}
          {l < lines.length - 1 && <br />}
        </React.Fragment>
      ))}
    </p>
  );
}

// ---------- Mount every island on the page ----------
const ISLANDS = { "hero-card": HeroCard, tagline: Tagline };

document.querySelectorAll("[data-island]").forEach((node) => {
  const Component = ISLANDS[node.dataset.island];
  const propsTag = node.querySelector("script.island-props");
  if (!Component || !propsTag) return;
  const props = JSON.parse(propsTag.textContent);
  // React replaces the plain server-rendered version with the animated one.
  createRoot(node).render(
    <MotionConfig reducedMotion="user"><Component {...props} /></MotionConfig>
  );
});
