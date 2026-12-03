let disposeCapitalEtf = () => {};

function renderCapitalEtf(data) {
  disposeCapitalEtf();
  const root = document.getElementById("capital-etf");
  const tabsSlot = document.getElementById("capital-etf-tabs-slot");
  document.getElementById("capital-etf-date").textContent = data?.date || "";
  root.replaceChildren();
  if (tabsSlot) tabsSlot.replaceChildren();

  function add(parent, tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    parent.append(node);
    return node;
  }

  function button(parent, text, callback) {
    const node = add(parent, "button", text);
    node.type = "button";
    node.onclick = callback;
    return node;
  }

  const overdue = data?.data_quality?.overdue || [];
  if (overdue.length) {
    const notice = add(root, "details", null, "etf-data-alert");
    add(notice, "summary", `数据待核 · ${overdue.length} 项份额或净值缺口已超过常规回补时限`);
    const list = add(notice, "ul");
    for (const item of overdue) {
      const field = item.field === "shares" ? "清算份额" : "单位净值";
      add(list, "li", `${item.code} · ${item.date} · ${field} · 滞后 ${item.trade_days} 个交易日`);
    }
  }

  const days = data?.timeline || [];
  if (!days.length || !data?.groups?.length || data.series_unit !== "shares") {
    add(root, "p", "该日期暂无宽基 ETF 份额曲线。", "muted");
    return;
  }

  const theme = getComputedStyle(root);
  const colorToken = (name, fallback = "") => theme.getPropertyValue(name).trim() || fallback;
  const mainColor = colorToken("--accent", "#4da3ff");
  const assetColor = colorToken("--accent-violet", "#9d7bff");
  const assetBarColor = "rgba(157, 123, 255, 0.14)";
  const assetBarCapColor = "rgba(157, 123, 255, 0.44)";
  const inflowColor = colorToken("--up", "#f24957");
  const outflowColor = colorToken("--down", "#1dc794");
  const gridColor = colorToken("--chart-grid", "rgba(255, 255, 255, 0.055)");
  const axisLineColor = "rgba(255, 255, 255, 0.08)";
  const zeroLineColor = "rgba(255, 255, 255, 0.16)";
  const crosshairColor = "rgba(255, 255, 255, 0.30)";
  const missingBarColor = "rgba(255, 255, 255, 0.22)";
  const anchorActiveColor = colorToken("--warn", "#f0b45a");
  const anchorMutedColor = "rgba(240, 180, 90, 0.42)";
  const labelColor = colorToken("--muted", "#848b99");
  const bgColor = colorToken("--chart-bg", "#090a0d");
  const chartFont = `500 11px ${colorToken("--terminal-font", "system-ui")}`;
  const colors = ["#f0b45a", "#9d7bff", "#e879b9", "#38d9a9", "#60a5fa", "#fb7185", "#94a3b8", "#c084fc"];
  const leftInset = 60;
  const rightInset = 62;
  const picked = new Map();
  const indexTabs = add(tabsSlot || root, "div", null, "etf-tabs");
  indexTabs.setAttribute("aria-label", "选择宽基指数");
  const toolbar = add(root, "div", null, "etf-toolbar");
  const metrics = add(toolbar, "div", null, "etf-metrics");
  function metric(label, kind) {
    const tile = add(metrics, "div", null, `etf-metric etf-metric-${kind}`);
    add(tile, "span", label);
    return {primary: add(tile, "strong"), secondary: add(tile, "small", null, "etf-metric-secondary")};
  }
  const {primary: headline, secondary: totalAssets} = metric("总份额", "shares");
  const periods = [[1, "当日"], [3, "近3日"], [5, "近5日"], [20, "近20日"]];
  const flowMetrics = periods.map(([days, label]) => [days, metric(`${label}净申赎`, "flow")]);
  const controls = add(root, "div", null, "etf-chart-controls");
  const basis = add(controls, "small");
  const ranges = add(controls, "div", null, "etf-ranges");
  const chart = add(root, "div", null, "etf-chart");
  const main = add(chart, "canvas");
  main.setAttribute("aria-label", "ETF 总份额曲线和总规模背景柱，左轴亿份，右轴亿元");
  const readout = add(chart, "div", null, "etf-readout");
  readout.hidden = true;
  const flowHeading = add(root, "div", null, "etf-flow-heading");
  const flowLabels = add(flowHeading, "div", null, "etf-flow-labels");
  add(flowLabels, "strong", "估算净申赎");
  add(flowLabels, "span", "申购", "etf-key-in");
  add(flowLabels, "span", "赎回", "etf-key-out");
  const flowSummary = add(flowHeading, "small");
  const flowChart = add(root, "div", null, "etf-chart etf-flow-chart");
  const bars = add(flowChart, "canvas");
  bars.setAttribute("aria-label", "估算净申赎柱状图，单位亿元");
  const flowReadout = add(flowChart, "div", null, "etf-readout");
  flowReadout.hidden = true;
  const navigator = add(root, "div", null, "etf-navigator");
  const ruler = add(navigator, "div", null, "etf-ruler");
  ruler.setAttribute("aria-hidden", "true");
  const selection = add(navigator, "div", null, "etf-selection");
  const leftHandle = button(selection, "", () => {});
  const rightHandle = button(selection, "", () => {});
  leftHandle.setAttribute("aria-label", "调整时间窗起点");
  rightHandle.setAttribute("aria-label", "调整时间窗终点");
  const caption = add(root, "div", null, "etf-caption");
  const activeRange = add(caption, "span");
  add(caption, "span", data.historical_frequency === "weekly"
    ? "历史周频 · 最近期日频 · ◆ 历史锚点" : "拖动窗口平移 · 拖动两端缩放");
  const detail = add(root, "section", null, "etf-products");
  add(detail, "h3", "跟踪 ETF");
  const cards = add(detail, "div", null, "etf-product-cards");
  const detailBody = add(detail, "div", null, "etf-product-details");
  let group = data.groups[0];
  const last = days.length - 1;
  const times = days.map(day => Date.parse(day));
  const position = index => (times[index] - times[0]) / Math.max(1, times[last] - times[0]);
  const minimum = Math.min(last, 4);
  let from = Math.max(0, last - 59);
  let to = last;
  let hover = null;
  let drag = null;
  let visibleBars = [];

  const tabs = data.groups.map(item => button(indexTabs, item.name, () => {
    group = item;
    picked.clear();
    hover = null;
    renderProducts();
    draw();
  }));
  const presets = [[20, "20日"], [60, "60日"], [0, "全部"]];
  const rangeButtons = presets.map(([count, label]) => button(ranges, label, () => {
    setWindow(count ? Math.max(0, last - count + 1) : 0, last);
  }));
  const dayIndex = day => days.indexOf(day);
  const events = data.anchors.map(([name, start, end]) => ({
    name, start, end, before: dayIndex(start), after: dayIndex(end),
  })).filter(event => event.before >= 0 && event.after >= 0);

  function renderRuler() {
    const month = new Date(times[0]);
    month.setUTCDate(1);
    while (month.getTime() <= times[last]) {
      const grade = month.getUTCMonth() === 0 ? "year" : month.getUTCMonth() % 3 === 0 ? "quarter" : "month";
      const tick = add(ruler, "span", null, `etf-tick etf-tick-${grade}`);
      tick.style.left = `${100 * Math.max(0, (month.getTime() - times[0]) / Math.max(1, times[last] - times[0]))}%`;
      if (grade !== "month") {
        add(tick, "span", grade === "year" ? String(month.getUTCFullYear()) : `${month.getUTCMonth() + 1}月`);
      }
      month.setUTCMonth(month.getUTCMonth() + 1);
    }
    for (const event of events) {
      const marker = button(navigator, "", () => setWindow(
        Math.max(0, event.before - 5), Math.min(last, event.after + 5)
      ));
      marker.className = "etf-anchor-marker";
      marker.style.left = `${100 * position(event.after)}%`;
      marker.onpointerdown = pointer => pointer.stopPropagation();
      marker.setAttribute("aria-label", `${event.name}，${event.start}至${event.end}`);
      add(marker, "span", `${event.name} · ${event.start} 至 ${event.end}`);
    }
  }

  function setWindow(start, end) {
    from = Math.max(0, Math.min(last - minimum, start));
    to = Math.max(from + minimum, Math.min(last, end));
    hover = null;
    draw();
  }

  function surface(canvas) {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const ratio = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(width * ratio)) canvas.width = Math.round(width * ratio);
    if (canvas.height !== Math.round(height * ratio)) canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    return {ctx, width, height};
  }

  function plot(canvas, lines, start, end) {
    const {ctx, width, height} = surface(canvas);
    const left = leftInset;
    const right = Math.max(left + 1, width - rightInset);
    const top = 18;
    const bottom = height - 30;
    const x = index => left + (times[index] - times[start]) / Math.max(1, times[end] - times[start]) * (right - left);
    function scale(unit) {
      const visible = lines.filter(line => line.unit === unit)
        .flatMap(({values}) => values.slice(start, end + 1).filter(Number.isFinite));
      if (!visible.length) return null;
      const min = Math.min(...visible);
      const max = Math.max(...visible);
      const pad = Math.max(1, (max - min) * .09);
      const low = unit === "亿元" ? 0 : Math.max(0, min - pad);
      const span = max + pad - low;
      return {low, span, y: value => bottom - (value - low) / span * (bottom - top)};
    }
    const axes = {"亿份": scale("亿份"), "亿元": scale("亿元")};
    if ((!axes.亿份 && !axes.亿元) || width <= left + rightInset || height < 20) return x;

    function drawAxisPill(ctx, text, px, py, bg, fg, align) {
      ctx.save();
      ctx.font = `600 10.5px ${colorToken("--terminal-font", "system-ui")}`;
      const padX = 5;
      const pillH = 17;
      const textW = ctx.measureText(text).width;
      const pillW = textW + padX * 2;
      const rx = align === "right" ? px - pillW : px;
      const ry = Math.max(top, Math.min(bottom - pillH, py - pillH / 2));
      ctx.fillStyle = bg;
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(rx, ry, pillW, pillH, 4);
      else ctx.rect(rx, ry, pillW, pillH);
      ctx.fill();
      ctx.fillStyle = fg;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(text, rx + pillW / 2, ry + pillH / 2 + 0.5);
      ctx.restore();
    }

    {
      ctx.font = chartFont;
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      for (let tick = 0; tick < 5; tick++) {
        const fraction = tick / 4;
        const at = Math.round(bottom - fraction * (bottom - top)) + 0.5;
        ctx.strokeStyle = gridColor;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(left, at);
        ctx.lineTo(right, at);
        ctx.stroke();
        for (const [unit, color, location, align] of [
          ["亿份", labelColor, left - 9, "right"], ["亿元", labelColor, right + 9, "left"],
        ]) {
          const axis = axes[unit];
          if (!axis) continue;
          ctx.fillStyle = color;
          ctx.textAlign = align;
          ctx.fillText((axis.low + fraction * axis.span).toLocaleString("zh-CN", {maximumFractionDigits: 1}), location, at);
        }
      }
      ctx.fillStyle = labelColor;
      const ticks = Math.min(width < 510 ? 3 : 6, end - start + 1);
      for (let tick = 0; tick < ticks; tick++) {
        const fraction = tick / Math.max(1, ticks - 1);
        const index = tick === 0 ? start : tick === ticks - 1 ? end
          : nearestTime(times[start] + fraction * (times[end] - times[start]));
        const tx = Math.round(x(index)) + 0.5;
        if (tick > 0 && tick < ticks - 1) {
          ctx.strokeStyle = gridColor;
          ctx.beginPath();
          ctx.moveTo(tx, top);
          ctx.lineTo(tx, bottom);
          ctx.stroke();
        }
        ctx.textAlign = tick === 0 ? "left" : tick === ticks - 1 ? "right" : "center";
        ctx.fillText(days[index].slice(end - start > 100 ? 0 : 5), x(index), height - 11);
      }
      ctx.strokeStyle = axisLineColor;
      ctx.beginPath();
      ctx.moveTo(left, bottom + 0.5);
      ctx.lineTo(right, bottom + 0.5);
      ctx.stroke();
    }

    const assetAxis = axes.亿元;
    const assetLine = lines.find(line => line.unit === "亿元");
    let lastAssetVal = null;
    if (assetAxis && assetLine) {
      for (let index = start; index <= end; index++) {
        const value = assetLine.values[index];
        if (!Number.isFinite(value) || value <= 0) continue;
        lastAssetVal = value;
        const at = x(index);
        const spacing = Math.min(
          index > start ? at - x(index - 1) : Infinity,
          index < end ? x(index + 1) - at : Infinity,
        );
        const barWidth = Math.min(14, Math.max(1.5, spacing * .68));
        const barLeft = Math.max(left, at - barWidth / 2);
        const barRight = Math.min(right, at + barWidth / 2);
        const y = assetAxis.y(value);
        ctx.fillStyle = assetBarColor;
        ctx.fillRect(barLeft, y, barRight - barLeft, bottom - y);
        ctx.fillStyle = assetBarCapColor;
        ctx.fillRect(barLeft, y, barRight - barLeft, Math.min(1.5, bottom - y));
      }
    }

    for (const event of events) {
      if (event.after < start || event.before > end) continue;
      const a = x(Math.max(start, event.before));
      const b = x(Math.min(end, event.after));
      ctx.fillStyle = hover != null && hover >= event.before && hover <= event.after ? anchorActiveColor : anchorMutedColor;
      const mark = Math.min(a, right - 3);
      ctx.fillRect(mark, top - 10, Math.max(3, b - mark), 3);
    }

    let lastPrimary = null;
    for (const {values, color, primary, unit} of lines) {
      if (unit === "亿元") continue;
      const axis = axes[unit];
      if (!axis) continue;
      const {y} = axis;
      const segments = [];
      let seg = [];
      const points = [];
      for (let index = start; index <= end; index++) {
        const value = values[index];
        if (!Number.isFinite(value)) {
          if (seg.length) { segments.push(seg); seg = []; }
          continue;
        }
        const pt = [x(index), y(value), value, index];
        seg.push(pt);
        if (primary) lastPrimary = pt;
        if ((seg.length === 1 || index === end) && (!Number.isFinite(values[index + 1]) || index === end)) {
          points.push(pt);
        }
      }
      if (seg.length) segments.push(seg);

      if (primary && segments.length) {
        const areaGrad = ctx.createLinearGradient(0, top, 0, bottom);
        areaGrad.addColorStop(0, "rgba(56, 189, 248, 0.24)");
        areaGrad.addColorStop(0.45, "rgba(139, 92, 246, 0.11)");
        areaGrad.addColorStop(0.85, "rgba(139, 92, 246, 0.02)");
        areaGrad.addColorStop(1, "rgba(139, 92, 246, 0.0)");
        ctx.fillStyle = areaGrad;
        for (const s of segments) {
          if (s.length < 2) continue;
          ctx.beginPath();
          ctx.moveTo(s[0][0], bottom);
          for (const [px, py] of s) ctx.lineTo(px, py);
          ctx.lineTo(s[s.length - 1][0], bottom);
          ctx.closePath();
          ctx.fill();
        }
      }

      const strokePaint = primary ? (() => {
        const g = ctx.createLinearGradient(left, 0, right, 0);
        g.addColorStop(0, "#38bdf8");
        g.addColorStop(0.52, "#60a5fa");
        g.addColorStop(0.82, "#a78bfa");
        g.addColorStop(1, "#e879f9");
        return g;
      })() : color;

      if (primary && segments.length) {
        ctx.save();
        ctx.strokeStyle = strokePaint;
        ctx.lineWidth = 5.5;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        ctx.globalAlpha = 0.26;
        ctx.shadowColor = "rgba(139, 92, 246, 0.65)";
        ctx.shadowBlur = 12;
        for (const s of segments) {
          ctx.beginPath();
          s.forEach(([px, py], i) => {
            if (i === 0) ctx.moveTo(px, py);
            else ctx.lineTo(px, py);
          });
          ctx.stroke();
        }
        ctx.restore();
      }

      ctx.save();
      ctx.strokeStyle = strokePaint;
      ctx.lineWidth = primary ? 2.4 : 1.4;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      if (primary) {
        ctx.shadowColor = "rgba(56, 189, 248, 0.65)";
        ctx.shadowBlur = 7;
      }
      for (const s of segments) {
        ctx.beginPath();
        s.forEach(([px, py], i) => {
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        });
        ctx.stroke();
      }
      ctx.restore();

      for (const [px, py] of points) {
        if (primary) {
          ctx.save();
          ctx.fillStyle = "rgba(232, 121, 249, 0.28)";
          ctx.beginPath();
          ctx.arc(px, py, 6.5, 0, 2 * Math.PI);
          ctx.fill();
          ctx.fillStyle = "#ffffff";
          ctx.strokeStyle = "#d946ef";
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(px, py, 3, 0, 2 * Math.PI);
          ctx.fill();
          ctx.stroke();
          ctx.restore();
        } else {
          ctx.fillStyle = color;
          ctx.beginPath();
          ctx.arc(px, py, 2.5, 0, 2 * Math.PI);
          ctx.fill();
        }
      }
    }

    if (lastPrimary) {
      const [, py, val] = lastPrimary;
      ctx.save();
      ctx.strokeStyle = "rgba(167, 139, 250, 0.34)";
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(left, py);
      ctx.lineTo(right, py);
      ctx.stroke();
      ctx.restore();
      const pillGrad = ctx.createLinearGradient(left - 56, 0, left, 0);
      pillGrad.addColorStop(0, "#2563eb");
      pillGrad.addColorStop(1, "#7c3aed");
      drawAxisPill(ctx, val.toLocaleString("zh-CN", {maximumFractionDigits: 1}), left - 4, py, pillGrad, "#ffffff", "right");
    }
    if (assetAxis && Number.isFinite(lastAssetVal)) {
      drawAxisPill(ctx, lastAssetVal.toLocaleString("zh-CN", {maximumFractionDigits: 1}), right + 4, assetAxis.y(lastAssetVal), "rgba(157, 123, 255, 0.24)", "#d6c8ff", "left");
    }

    if (hover != null) {
      const hx = Math.round(x(hover)) + 0.5;
      ctx.save();
      ctx.strokeStyle = crosshairColor;
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(hx, top);
      ctx.lineTo(hx, bottom);
      ctx.stroke();
      ctx.restore();

      const primaryLine = lines.find(l => l.primary && l.unit === "亿份");
      const primaryAxis = axes.亿份;
      const hoverVal = primaryLine?.values[hover];
      if (primaryAxis && Number.isFinite(hoverVal)) {
        const hy = primaryAxis.y(hoverVal);
        ctx.save();
        ctx.fillStyle = bgColor;
        ctx.strokeStyle = mainColor;
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.arc(x(hover), hy, 4.2, 0, 2 * Math.PI);
        ctx.fill();
        ctx.stroke();
        ctx.restore();
      }
    }
    return x;
  }

  function draw() {
    const toYi = values => (values || []).map(value => value == null ? null : value / 1e8);
    const series = toYi(group.series);
    const assets = toYi(group.asset_series);
    const lines = [
      {name: "总份额", unit: "亿份", values: series, color: mainColor, primary: true},
      {name: "总规模", unit: "亿元", values: assets, color: assetColor, primary: true},
    ];
    for (const [product, color] of picked) lines.push({
      name: product.code, unit: "亿份", values: toYi(product.series), color,
    });
    tabs.forEach((tab, index) => tab.setAttribute("aria-pressed", String(data.groups[index] === group)));
    rangeButtons.forEach((tab, index) => {
      const [count] = presets[index];
      tab.setAttribute("aria-pressed", String(to === last && from === (count ? Math.max(0, last - count + 1) : 0)));
    });
    const latest = series.findLastIndex(Number.isFinite);
    const latestAssets = assets.findLastIndex(Number.isFinite);
    const coverage = group.series_coverage?.[latest]?.[0];
    const format = value => value.toLocaleString("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
    headline.textContent = latest < 0 ? "—" : `${format(series[latest])} 亿份`;
    totalAssets.textContent = latestAssets < 0 ? "总规模待补" : `总规模 ${format(assets[latestAssets])} 亿元`;
    totalAssets.title = latestAssets < 0 ? "" : days[latestAssets];
    for (const [period, metricValue] of flowMetrics) {
      setFlow(metricValue.primary, group.share_flows?.[period], "shares");
      setFlow(metricValue.secondary, group.flows[period], "amount", true);
    }
    basis.textContent = latest < 0 ? "暂无完整份额"
      : `${coverage} 只 ETF · 份额截至 ${days[latest]}${latestAssets >= 0 && latestAssets !== latest ? ` · 规模截至 ${days[latestAssets]}` : ""} · 左轴份额 / 右轴规模`;
    activeRange.textContent = `${days[from]} — ${days[to]}`;
    plot(main, lines, from, to);
    drawAmountBars();
    selection.style.left = `${100 * position(from)}%`;
    selection.style.width = `${100 * (position(to) - position(from))}%`;
    leftHandle.setAttribute("aria-valuetext", days[from]);
    rightHandle.setAttribute("aria-valuetext", days[to]);
    readout.hidden = hover == null;
    if (hover != null) {
      const event = events.find(item => hover >= item.before && hover <= item.after);
      readout.textContent = [days[hover], ...(event ? [event.name] : []), ...lines.map(({name, values, unit}) => {
        const value = values[hover];
        return `${name} ${Number.isFinite(value) ? format(value) + " " + unit : "缺数"}`;
      })].join("  ·  ");
    }
  }

  function bucketAmounts() {
    const periods = (group.amount_intervals || []).filter(period =>
      period.start >= days[from] && period.end <= days[to]
    );
    const weekly = periods.some(period => period.method === "weekly") || to - from >= 60;
    const bins = new Map();
    for (const period of periods) {
      const end = new Date(period.end);
      const offset = (end.getUTCDay() + 6) % 7;
      const week = end.getTime() - offset * 86400000;
      const key = weekly ? week : period.end;
      const bucket = bins.get(key) || {start: period.start, amount: 0, missing: false, estimate: false};
      bucket.end = period.end;
      bucket.estimate ||= period.method === "weekly";
      bucket.missing ||= period.amount == null;
      if (period.amount != null) bucket.amount += period.amount;
      bins.set(key, bucket);
    }
    return {weekly, bins: [...bins.values()]};
  }

  function drawAmountBars() {
    const {weekly, bins} = bucketAmounts();
    visibleBars = bins;
    const complete = bins.filter(bin => !bin.missing);
    const total = complete.reduce((value, bin) => value + bin.amount, 0) / 1e8;
    const estimated = bins.some(bin => bin.estimate);
    const coverage = complete.length < bins.length ? ` · ${complete.length}/${bins.length} 期可用` : "";
    const amountText = value => `${value > 0 ? "+" : ""}${value.toFixed(2)}`;
    flowSummary.textContent = complete.length
      ? `${weekly ? "周频" : "日频"} · 窗口${coverage ? "已覆盖" : ""}累计 ${amountText(total)} 亿元${coverage}${estimated ? " · 含周度估算" : ""}`
      : "所选区间暂无完整金额";
    const {ctx, width, height} = surface(bars);
    const left = leftInset;
    const right = Math.max(left + 1, width - rightInset);
    const top = 11;
    const bottom = height - 18;
    if (!bins.length || width < 80 || height < 20) {
      flowReadout.hidden = true;
      return;
    }
    const x = day => left + (Date.parse(day) - times[from]) / Math.max(1, times[to] - times[from]) * (right - left);
    const values = complete.map(bin => bin.amount / 1e8);
    const bound = Math.max(1, ...values.map(Math.abs)) * 1.1;
    const y = value => top + (bound - value) / (bound * 2) * (bottom - top);
    const zero = y(0);
    ctx.font = chartFont;
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillStyle = labelColor;
    for (const value of [bound / 1.1, 0, -bound / 1.1]) {
      const at = Math.round(y(value)) + 0.5;
      ctx.strokeStyle = value === 0 ? zeroLineColor : gridColor;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(left, at);
      ctx.lineTo(right, at);
      ctx.stroke();
      ctx.fillText(value.toLocaleString("zh-CN", {maximumFractionDigits: 1}), left - 9, at);
    }
    const barWidth = Math.min(14, Math.max(2, (right - left) / bins.length * .66));
    for (const bin of bins) {
      const at = Math.min(right - barWidth, Math.max(left, x(bin.end) - barWidth / 2));
      if (bin.missing) {
        ctx.fillStyle = missingBarColor;
        ctx.fillRect(at, zero - 1, barWidth, 2);
        continue;
      }
      const end = y(bin.amount / 1e8);
      ctx.fillStyle = bin.amount < 0 ? outflowColor : inflowColor;
      ctx.globalAlpha = 0.86;
      const barY = Math.min(zero, end);
      const barH = Math.max(1.5, Math.abs(zero - end));
      if (ctx.roundRect && barWidth >= 4 && barH >= 3) {
        ctx.beginPath();
        const r = Math.min(2, barWidth / 2);
        ctx.roundRect(at, barY, barWidth, barH, bin.amount < 0 ? [0, 0, r, r] : [r, r, 0, 0]);
        ctx.fill();
      } else {
        ctx.fillRect(at, barY, barWidth, barH);
      }
      ctx.globalAlpha = 1;
    }
    const hovered = hover == null ? null : bins.find(bin => days[hover] > bin.start && days[hover] <= bin.end);
    flowReadout.hidden = !hovered;
    if (hovered) {
      const at = Math.round(x(days[hover])) + 0.5;
      ctx.save();
      ctx.strokeStyle = crosshairColor;
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(at, top);
      ctx.lineTo(at, bottom);
      ctx.stroke();
      ctx.restore();
      const label = weekly ? `${hovered.start} → ${hovered.end}` : hovered.end;
      const value = hovered.missing ? "数据待补" : `${amountText(hovered.amount / 1e8)} 亿元`;
      flowReadout.textContent = `${label} · ${value}${hovered.estimate ? " · 周度估算" : ""}`;
    }
  }

  function nearestTime(time) {
    let low = 0;
    let high = last;
    while (low < high) {
      const middle = Math.floor((low + high) / 2);
      if (times[middle] < time) low = middle + 1;
      else high = middle;
    }
    return low > 0 && time - times[low - 1] < times[low] - time ? low - 1 : low;
  }

  function timeAt(event, node) {
    const box = node.getBoundingClientRect();
    const fraction = Math.max(0, Math.min(1, (event.clientX - box.left) / Math.max(1, box.width)));
    return times[0] + fraction * (times[last] - times[0]);
  }

  navigator.onpointerdown = event => {
    if (event.button !== 0) return;
    const time = timeAt(event, navigator);
    const point = nearestTime(time);
    const mode = event.target === leftHandle ? "left" : event.target === rightHandle ? "right" : "move";
    if (mode === "move" && (point < from || point > to)) {
      const span = times[to] - times[from];
      const start = Math.max(times[0], Math.min(times[last] - span, time - span / 2));
      setWindow(nearestTime(start), nearestTime(start + span));
    }
    drag = {time, mode, start: from, end: to};
    navigator.setPointerCapture(event.pointerId);
  };
  navigator.onpointermove = event => {
    if (!drag) return;
    const delta = timeAt(event, navigator) - drag.time;
    if (drag.mode === "left") setWindow(Math.min(nearestTime(times[drag.start] + delta), drag.end - minimum), drag.end);
    else if (drag.mode === "right") setWindow(drag.start, nearestTime(times[drag.end] + delta));
    else {
      const span = times[drag.end] - times[drag.start];
      const start = Math.max(times[0], Math.min(times[last] - span, times[drag.start] + delta));
      setWindow(nearestTime(start), nearestTime(start + span));
    }
  };
  navigator.onpointerup = navigator.onpointercancel = navigator.onlostpointercapture = () => { drag = null; };
  [leftHandle, rightHandle].forEach((handle, index) => {
    handle.onkeydown = event => {
      if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
      event.preventDefault();
      const shift = (event.key === "ArrowLeft" ? -1 : 1) * (event.shiftKey ? 5 : 1);
      if (index === 0) setWindow(Math.min(from + shift, to - minimum), to);
      else setWindow(from, Math.max(from + minimum, to + shift));
    };
  });
  main.onpointermove = event => {
    const box = main.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (event.clientX - box.left - leftInset) / Math.max(1, box.width - leftInset - rightInset)));
    hover = nearestTime(times[from] + ratio * (times[to] - times[from]));
    draw();
  };
  main.onpointerleave = () => { hover = null; draw(); };
  bars.onpointermove = event => {
    if (!visibleBars.length) return;
    const box = bars.getBoundingClientRect();
    const fraction = Math.max(0, Math.min(1, (event.clientX - box.left - leftInset) / Math.max(1, box.width - leftInset - rightInset)));
    const at = times[from] + fraction * (times[to] - times[from]);
    const nearest = visibleBars.reduce((best, bin) =>
      Math.abs(Date.parse(bin.end) - at) < Math.abs(Date.parse(best.end) - at) ? bin : best
    );
    hover = dayIndex(nearest.end);
    draw();
  };
  bars.onpointerleave = main.onpointerleave;

  const managers = {
    "510300": "华泰柏瑞", "510310": "易方达", "510330": "华夏", "510360": "广发",
    "510380": "国寿安保", "515660": "国联安", "159919": "嘉实",
    "510500": "南方", "512500": "华夏", "512510": "华泰柏瑞", "159922": "嘉实",
    "512100": "南方", "516300": "华泰柏瑞", "560010": "广发", "560110": "汇添富",
    "159633": "易方达", "159845": "华夏",
    "588000": "华夏", "588050": "工银", "588060": "广发", "588080": "易方达",
    "588090": "华泰柏瑞", "588180": "国联安", "588870": "汇添富",
    "159908": "博时", "159915": "易方达", "159952": "广发", "159971": "富国", "159977": "天弘",
  };
  const sharesText = value => value == null ? "—" : `${(value / 1e8).toFixed(2)} 亿份`;

  function setFlow(node, flow, field = "amount", secondary = false) {
    const {available, expected} = flow || {};
    const amount = flow?.[field];
    const unit = field === "shares" ? "亿份" : "亿元";
    const value = amount == null ? (secondary ? "估算金额待补" : "待补")
      : `${amount > 0 ? "+" : ""}${(amount / 1e8).toFixed(2)} ${unit}`;
    node.textContent = amount != null && available < expected ? `${value} · 部分` : value;
    node.title = available < expected ? `覆盖 ${available}/${expected} 个产品交易日` : "";
    if (!secondary) {
      node.classList.toggle("is-up", amount > 0);
      node.classList.toggle("is-down", amount < 0);
      node.style.color = amount > 0 ? inflowColor : amount < 0 ? outflowColor : "";
    }
  }

  function renderDetails() {
    detailBody.replaceChildren();
    for (const [product, color] of picked) {
      const row = add(detailBody, "div", null, "etf-product-strip");
      row.style.setProperty("--product-color", color);
      const identity = add(row, "strong", `${managers[product.code] || product.name} · ${product.code}`);
      identity.title = product.name;
      for (const [period, label] of periods) {
        const cell = add(row, "div");
        add(cell, "span", `${label}净申赎`);
        setFlow(add(cell, "b"), product.flows[period]);
      }
    }
  }

  function renderProducts() {
    cards.replaceChildren();
    for (const [index, product] of group.products.entries()) {
      const color = colors[index % colors.length];
      const toggle = button(cards, "", () => {
        if (picked.has(product)) picked.delete(product);
        else picked.set(product, color);
        toggle.setAttribute("aria-pressed", String(picked.has(product)));
        renderDetails();
        draw();
      });
      toggle.className = "etf-product-card";
      toggle.style.setProperty("--product-color", color);
      toggle.setAttribute("aria-pressed", String(picked.has(product)));
      toggle.title = `${product.name} · ${product.code}${product.shares_date ? ` · 份额截至 ${product.shares_date}` : ""}`;
      const topRow = add(toggle, "div", null, "etf-card-row etf-card-top");
      add(topRow, "strong", managers[product.code] || product.name);
      add(topRow, "span", sharesText(product.shares), "etf-card-shares");
      const botRow = add(toggle, "div", null, "etf-card-row etf-card-bot");
      add(botRow, "small", "当日", "etf-card-daily");
      const flow = add(botRow, "b");
      setFlow(flow, product.share_flows?.[1], "shares");
      flow.setAttribute("aria-label", `当日净申赎份额 ${flow.textContent}`);
    }
    renderDetails();
  }

  const resize = new ResizeObserver(draw);
  resize.observe(chart);
  disposeCapitalEtf = () => resize.disconnect();
  renderRuler();
  renderProducts();
  draw();
}
