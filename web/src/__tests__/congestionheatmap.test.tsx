import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { FullShell } from "../api/types";
import { CongestionHeatmap } from "../components/CongestionHeatmap";

// a static render measures nothing
vi.mock("../hooks/useWidth", () => ({ useWidth: () => [() => {}, 800] }));

const shell = (alt: number, inc: number, n: number, over: Partial<FullShell> = {}): FullShell => ({
  alt_bin_km: alt,
  inc_bin_deg: inc,
  object_count: n,
  operator_id: 1,
  operator_name: "SpaceX",
  operator_objects: n,
  ...over,
});
const FULLEST = [
  shell(450, 50, 3811, { operator_objects: 3780 }),
  shell(450, 40, 3181),
  shell(1450, 0, 900, { operator_id: 5, operator_name: "Zhongguo Weixing Wangluo Jituan YG" }),
  shell(300, 95, 8, { operator_id: null, operator_name: null, operator_objects: null }),
];
const BINS = [...FULLEST, { alt_bin_km: 550, inc_bin_deg: 95, object_count: 1000 }];
const draw = (maxAltKm: number, fullest?: FullShell[]) =>
  renderToStaticMarkup(
    <StaticRouter location="/operators">
      <CongestionHeatmap bins={BINS} fullest={fullest} maxAltKm={maxAltKm} />
    </StaticRouter>,
  );
const text = (html: string) => html.replace(/<title>[^<]*<\/title>/g, "").replace(/<[^>]+>/g, "|").replace(/\|+/g, "|");

/** The map names no shell unless a pointer is on it, and half its panel stood empty on a wide screen. */
describe("the fullest shells beside the congestion map", () => {
  it("say where they are, how many objects they hold and whose most of them are", () => {
    const html = draw(2000, FULLEST);
    expect(text(html)).toContain("|450 to 500 km, 50 to 55°|3,811|SpaceX| owns 3,780|");
    expect(text(html)).toContain("|450 to 500 km, 40 to 45°|3,181|SpaceX| owns all of them|");
    expect(text(html)).toContain("|1450 to 1500 km, 0 to 5°|900|China Satellite Network Group| owns all of them|");
    expect(text(html)).toContain("|300 to 350 km, 95 to 100°|8|no owner on record|");
    expect(html).toContain('href="/operators/5"');
  });

  it("are counted against the objects on the same map", () => {
    expect(text(draw(2000, FULLEST))).toContain("Together they hold 88.8% of the 8,900 objects on this map.");
    // a map that ends lower has fewer objects, and names no shell above its edge
    const low = text(draw(1250, FULLEST));
    expect(low).not.toContain("1450 to 1500 km");
    expect(low).toContain("Together they hold 87.5% of the 8,000 objects on this map.");
  });

  it("are left out for an API that does not send them", () => {
    expect(draw(2000)).not.toContain("fullest shells");
  });
});

/** The line under the map called the whole field a "LEO focus" and its shells bins, and gave the
    fullest one a third time. The two ends of the colour scale said "low" and "high (log)". */
it("says what a cell is and what the ends of its colours stand for", () => {
  const html = text(draw(2000, FULLEST));
  expect(html).toContain("|Each cell is a shell of 50 km by 5°, and 5 of the 1,440 hold objects.|");
  expect(html).toContain("|1|3,811 objects (log)|");
  expect(html).not.toMatch(/bins|LEO focus|peak/);
});

it("counts one object as one in the text of a cell", () => {
  const html = renderToStaticMarkup(
    <CongestionHeatmap bins={[shell(1150, 45, 1), shell(450, 50, 3811)]} maxAltKm={2000} />,
  );
  expect(html).toContain("<title>1150–1200 km · 45–50° · 1 object</title>");
  expect(html).toContain("<title>450–500 km · 50–55° · 3,811 objects</title>");
});
