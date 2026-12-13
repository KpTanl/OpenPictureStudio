// 官网三种语言的页面共用这一份脚本。要显示的文字都写在各语言的 HTML 里，这里不写任何一种语言的字
(() => {
  // 下载按钮：页面里写的是发布页；查到最新发布后换成安装包直链，一点就下载
  const setups = document.querySelectorAll("[data-setup]");
  const megabytes = new Intl.NumberFormat(document.documentElement.lang, { style: "unit", unit: "megabyte" });
  const useSetup = (setup) => {
    const title = setup.name ? `${setup.name} · ${megabytes.format(Math.round(setup.size / 1048576))}` : setup.title;
    setups.forEach((a) => { a.href = setup.url; if (title) a.title = title; });
  };
  let savedSetup = null;
  try { savedSetup = JSON.parse(sessionStorage.getItem("ops-setup")); } catch {}
  if (savedSetup) useSetup(savedSetup);
  else if (setups.length) {
    fetch("https://api.github.com/repos/KpTanl/OpenPictureStudio/releases/latest")
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((release) => {
        const asset = release.assets.find((a) => /-setup\.exe$/i.test(a.name));
        if (!asset) return;
        const setup = { url: asset.browser_download_url, name: asset.name, size: asset.size };
        try { sessionStorage.setItem("ops-setup", JSON.stringify(setup)); } catch {}
        useSetup(setup);
      })
      .catch(() => {});
  }

  // 全站光标：对焦框跟着鼠标走。指到能点的东西上合焦，按下时收紧；颜色跟着底色换，
  // 首屏放大镜本身就是光标，在那里让开。触屏和触控笔不用它
  const af = document.querySelector(".af");
  const afTag = af.querySelector(".af-tag");
  const fine = matchMedia("(hover: hover) and (pointer: fine)");
  document.addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse" || !fine.matches) return;
    af.style.translate = `${e.clientX}px ${e.clientY}px`;
    if (af.classList.contains("photo")) af.classList.toggle("flip", e.clientX + afTag.offsetWidth + 60 > innerWidth);
    document.documentElement.classList.add("af-on");
    af.classList.add("show");
  }, { passive: true });
  document.addEventListener("pointerover", (e) => {
    if (e.pointerType !== "mouse") return;
    const t = e.target;
    af.classList.toggle("on-hot", !!t.closest(".hot"));
    af.classList.toggle("link", !!t.closest("a[href], button:not(:disabled), input:not(:disabled), summary, .dev-photo"));
    af.classList.toggle("off", !!t.closest(".compare"));
  });
  document.addEventListener("pointerout", (e) => { if (!e.relatedTarget) af.classList.remove("show"); });
  document.addEventListener("pointerdown", (e) => { if (e.pointerType === "mouse") af.classList.add("down"); });
  document.addEventListener("pointerup", () => af.classList.remove("down"));

  // 首屏对比镜头：圆心就在指针或手指下，圆里是放大的调色后。触屏的圆大一些，指尖只挡住中间；
  // 手指左右拖动放大镜跟着走，上下拖动照常滚动页面
  const lens = document.querySelector(".compare");
  let timer;
  const show = (e) => {
    const r = lens.getBoundingClientRect();
    // 浏览器或外层有缩放时，屏幕上的距离换回元素自己的尺寸，圆心才对得准手指
    const k = r.width ? lens.offsetWidth / r.width : 1;
    const lr = lens.offsetWidth * (e.pointerType === "mouse" ? 0.17 : 0.21);
    lens.style.setProperty("--lx", `${(e.clientX - r.left) * k}px`);
    lens.style.setProperty("--ly", `${(e.clientY - r.top) * k}px`);
    lens.style.setProperty("--lr", `${lr}px`);
    lens.classList.add("lens");
    clearTimeout(timer);
  };
  const hide = (e) => {
    clearTimeout(timer);
    timer = setTimeout(() => lens.classList.remove("lens"), e.pointerType === "mouse" ? 0 : 1500);
  };
  lens.addEventListener("pointerdown", show);
  lens.addEventListener("pointermove", show);
  lens.addEventListener("pointerleave", hide);
  lens.addEventListener("pointercancel", hide);

  // 镜片：作者的调色、只换 OPS 观感，或调色后再加一种 OPS 效果；扫线和放大镜都对比原片和所选镜片
  const edit = lens.querySelector(".layer-edit img");
  const labels = lens.querySelectorAll(".layer-edit .tag, .ring span");
  const wiped = lens.querySelectorAll(".layer-edit, .sweep");
  const buttons = document.querySelectorAll(".lenses button");
  const editAlt = edit.alt;
  const lookAlt = document.querySelector(".lenses").dataset.alt;
  let pick = 0;
  buttons.forEach((button) => button.addEventListener("click", async () => {
    const id = ++pick;
    const look = button.dataset.look;
    const name = button.textContent.trim();
    const next = new Image();
    next.sizes = edit.sizes;
    next.srcset = [720, 1200, 1800].map((w) => `../assets/lotus-${look}-${w}.webp ${w}w`).join(", ");
    next.src = `../assets/lotus-${look}-720.webp`;
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    try { await next.decode(); } catch { /* 解码失败也照常换，浏览器自己加载 */ }
    if (id !== pick) return;
    edit.srcset = next.srcset;
    edit.src = next.src;
    edit.alt = look === "edit" ? editAlt : button.dataset.alt || lookAlt.replace("{name}", name);
    labels.forEach((label) => { label.textContent = name; });
    wiped.forEach((el) => { el.style.animation = "none"; void el.offsetWidth; el.style.animation = ""; });
  }));

  // 显影：一共 0–4 五步。页面始终正常滚动，下面几种方式都能切换步骤
  const dev = document.querySelector(".develop");
  const photo = dev.querySelector(".dev-photo");
  const layers = [...photo.querySelectorAll(".dev-layer")];
  const line = photo.querySelector(".dev-line");
  const rail = dev.querySelector(".dev-rail");
  const items = dev.querySelectorAll(".dev-steps button");
  const dots = rail.querySelectorAll("button");
  const counts = [...dev.querySelectorAll(".dev-count"), afTag.firstElementChild];
  const [prev, next] = dev.querySelectorAll(".dev-nav [data-by]");
  const names = layers.map((layer) => layer.dataset.step);
  const last = layers.length - 1;
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const wipe = { duration: still ? 0 : 900, easing: "cubic-bezier(.65, 0, .35, 1)" };
  let step = still ? last : 0;
  let moving = [];
  let auto = 0;
  let touched = still;
  let played = still;

  const reveal = (n) => layers.forEach((layer, i) => layer.classList.toggle("on", i <= n));
  const mark = (n) => {
    const current = (el, on) => (on ? el.setAttribute("aria-current", "step") : el.removeAttribute("aria-current"));
    items.forEach((item, i) => current(item, i === n));
    dots.forEach((dot, i) => { dot.classList.toggle("on", i <= n); current(dot, i === n); });
    rail.style.setProperty("--fill", n / last);
    counts.forEach((count) => { count.textContent = `0${n} / 0${last}`; });
    prev.disabled = n === 0;
    next.disabled = n === last;
  };
  const go = (to) => {
    to = Math.max(0, Math.min(last, to));
    if (to === step) return;
    moving.forEach((animation) => animation.cancel());
    const from = step;
    const back = to < from;
    step = to;
    mark(to);
    if (!wipe.duration) { reveal(to); return; }
    // 前进：新的一步从左往右盖上来；后退：当前这步从右往左揭开。中间跳过的步骤先藏起来
    const top = layers[back ? from : to];
    layers.forEach((layer, i) => layer.classList.toggle("on", back ? i <= to || i === from : i <= from || i === to));
    const shown = "inset(0 0 0 0)";
    const hidden = "inset(0 100% 0 0)";
    line.classList.toggle("back", back);
    line.firstElementChild.textContent = names[to];
    moving = [
      top.animate({ clipPath: back ? [shown, hidden] : [hidden, shown] }, { ...wipe, fill: "forwards" }),
      line.animate(back
        ? [{ left: "100%", opacity: 1 }, { left: "8%", opacity: 1, offset: 0.92 }, { left: "0%", opacity: 0 }]
        : [{ left: "0%", opacity: 1 }, { left: "92%", opacity: 1, offset: 0.92 }, { left: "100%", opacity: 0 }], wipe),
    ];
    moving[0].finished.then((done) => { reveal(to); done.cancel(); }, () => {});
  };

  // 自动播放：第一次滚到眼前时从原片播到成片；动过任何控件就不再自动播
  const stopAuto = () => { clearTimeout(auto); auto = 0; };
  const tick = () => {
    if (step < last) { go(step + 1); auto = setTimeout(tick, 1900); } else { auto = 0; played = true; }
  };
  const user = (to) => { touched = true; stopAuto(); go(to); };
  new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) { stopAuto(); return; }
    if (!touched && !played && !auto) auto = setTimeout(tick, 600);
  }, { threshold: 0.6 }).observe(photo);

  // 历史列表、进度点、上一步/下一步
  dev.addEventListener("click", (e) => {
    const target = e.target.closest("[data-go], [data-by]");
    if (target) user(target.dataset.go !== undefined ? +target.dataset.go : step + +target.dataset.by);
  });
  dev.querySelector(".dev-replay").addEventListener("click", () => {
    touched = false;
    played = false;
    stopAuto();
    go(0);
    auto = setTimeout(tick, wipe.duration + 500);
  });
  dev.addEventListener("keydown", (e) => {
    if (!e.target.closest("button")) return;
    const by = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (by && !e.target.closest(".dev-nav")) { e.preventDefault(); user(step + by); }
  });

  // 照片：点一下前进，到成片后回到原片；鼠标主动移到照片上之后，滚轮切换步骤，
  // 到第一步或最后一步就放行，页面接着滚。页面滚动时照片从指针下经过不会被抓住
  let aimed = false;
  let sum = 0;
  let hold = 0;
  let swipe = null;
  let swiped = false;
  photo.addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse") return;
    if (e.movementX || e.movementY) aimed = true;
    af.classList.toggle("photo", aimed);
  });
  // 放开滚轮：页面接着滚，要再动一下鼠标才重新接管
  const letGo = () => { aimed = false; sum = 0; af.classList.remove("photo"); };
  photo.addEventListener("pointerleave", letGo);
  photo.addEventListener("wheel", (e) => {
    if (!aimed || e.ctrlKey || !e.deltaY) return;
    const now = performance.now();
    if (now < hold) { e.preventDefault(); return; }
    const down = e.deltaY > 0;
    if ((down && step === last) || (!down && step === 0)) { letGo(); return; }
    e.preventDefault();
    sum += e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
    if (Math.abs(sum) >= 40) { user(step + Math.sign(sum)); sum = 0; hold = now + 450; }
  }, { passive: false });
  photo.addEventListener("pointerdown", (e) => { if (e.pointerType !== "mouse") swipe = e.clientX; });
  photo.addEventListener("pointercancel", () => { swipe = null; });
  photo.addEventListener("pointerup", (e) => {
    if (swipe === null) return;
    const dx = e.clientX - swipe;
    swipe = null;
    if (Math.abs(dx) > 40) { swiped = true; user(step + (dx < 0 ? 1 : -1)); }
  });
  photo.addEventListener("click", () => {
    if (swiped) { swiped = false; return; }
    user(step === last ? 0 : step + 1);
  });

  reveal(step);
  mark(step);

  // 能力配图：滚到眼前时播一次
  const seen = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        entry.target.classList.add("in");
        seen.unobserve(entry.target);
      }
    }
  }, { threshold: 0.35 });
  document.querySelectorAll(".row").forEach((row) => seen.observe(row));
})();
