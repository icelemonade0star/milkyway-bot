"use strict";

const byId = id => document.getElementById(id);
const {deck, back} = JSON.parse(byId("data").textContent);
const amount = byId("amount");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const slots = [];
const selected = [];
const wait = ms => new Promise(done => setTimeout(done, ms));
let backArt, pool, order, limit;
let round = 0;
let perRow = 0;

// 배경의 구름과 별은 고정된 난수로 그려 매번 같은 풍경이 나온다.
function paintScene() {
    let seed = 11;
    const rand = () => (seed = seed * 16807 % 2147483647) / 2147483647;
    const bank = (base, swell, size, phase) => {
        let x = -80, y = base, path = `M${x} ${base}`;
        while (x < 1700) {
            const step = size * (.55 + rand());
            x += step;
            y = base + Math.sin(x / 260 + phase) * swell + (rand() - .5) * size * .4;
            const r = (step * (.6 + rand() * .08) + Math.abs(y - base) * .05).toFixed(1);
            path += `A${r} ${r} 0 0 1 ${x.toFixed(1)} ${y.toFixed(1)}`;
        }
        return path + "V900H-80Z";
    };
    const cloud = (id, light, top, bottom, path) =>
        `<linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="${top}"/><stop offset=".45" stop-color="${bottom}"/></linearGradient>
         <path d="${path}" fill="${light}"/><path d="${path}" transform="translate(5 9)" fill="url(#${id})"/>`;
    byId("far").innerHTML =
        cloud("c1", "#ffdcc8", "#eab2c9", "#c58fc6", bank(150, 42, 120, 0)) +
        cloud("c2", "#fbd0d6", "#c094d3", "#9474c0", bank(245, 34, 150, 2.2));
    byId("near").innerHTML =
        cloud("c3", "#dcbdf0", "#9a7ccc", "#6a52ac", bank(105, 26, 170, 4)) +
        cloud("c4", "#ab90dc", "#6650ab", "#3f328a", bank(185, 20, 210, 1));
    const spark = "M0-12Q1.2-1.2 12 0 1.2 1.2 0 12-1.2 1.2-12 0-1.2-1.2 0-12";
    let stars = "";
    for (let i = 0; i < 130; i++) {
        const x = rand() * 1600, y = 900 * rand() ** 1.5;
        // 제목이 놓이는 자리에는 별을 두지 않는다. 글자 사이 점처럼 보인다.
        if (x > 430 && x < 1170 && y > 70 && y < 210) continue;
        stars += `<circle cx="${x.toFixed()}" cy="${y.toFixed()}" r="${(.7 + rand() * 1.3).toFixed(1)}" opacity="${((1 - y / 1050) * (.4 + rand() * .6)).toFixed(2)}"/>`;
    }
    for (const [x, y, s] of [[90,120,1],[330,70,.6],[400,150,.8],[770,50,1.2],[1210,190,.7],[1480,180,1.1],[1330,60,.6],[700,390,.7],[60,430,.7],[1545,470,.8]]) {
        stars += `<g transform="translate(${x} ${y}) scale(${s})"><path class="twinkle" style="animation-delay:-${(x % 7) / 1.5}s" d="${spark}" fill="#ffe9b8"/></g>`;
    }
    byId("stars").innerHTML = `<defs><linearGradient id="trail"><stop stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#fff4d6"/></linearGradient></defs>
        <g fill="#fff6e4">${stars}</g><path d="M1180 130 1290 78 1181 133Z" transform="matrix(-1 0 0 1 1600 0)" fill="url(#trail)"/>`;
}
paintScene();

function show(id) {
    for (const view of ["setup", "picking", "reading"]) byId(view).hidden = view !== id;
    document.body.dataset.view = id;
    byId("reset").hidden = id === "setup";
    byId("error").hidden = true;
    window.scrollTo(0, 0);
}

function error(message) {
    byId("error").textContent = message;
    byId("error").hidden = false;
}

// 화면 표시용 이미지의 기본 저장 동작만 제한한다. 페이지의 텍스트 선택은 유지한다.
for (const area of document.querySelectorAll(".art")) {
    for (const event of ["contextmenu", "dragstart", "copy", "selectstart"]) {
        area.addEventListener(event, e => e.preventDefault());
    }
}

async function loadArt(card) {
    const response = await fetch("/tarot/art/" + card.id + "/" + card.version, {
        headers: {"X-Tarot-Table": "1"}, cache: "no-store",
    });
    if (!response.ok) throw new Error("이미지 불러오기 실패");
    return createImageBitmap(await response.blob());
}

function draw(canvas, image, inverted = false) {
    const ctx = canvas.getContext("2d");
    ctx.setTransform(...(inverted ? [-1, 0, 0, -1, canvas.width, canvas.height] : [1, 0, 0, 1, 0, 0]));
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
}

function paint(image, width, inverted = false) {
    const canvas = document.createElement("canvas");
    canvas.width = Math.min(width, image.width);
    canvas.height = canvas.width * 1.5;
    draw(canvas, image, inverted);
    return canvas;
}

// 첫 화면 맨 앞 카드는 고른 덱을 대표하는 그림을 보여 준다.
let coverTurn = 0;
async function showCover() {
    const front = byId("fan").lastElementChild;
    if (!front) return;
    const turn = ++coverTurn;
    const key = byId("decks").querySelector(":checked").value === "minor" ? "cups-01" : "major-17";
    const cover = pool.find(card => card.id === key);
    draw(front, backArt);
    if (!cover) return;
    try {
        const image = await loadArt(cover);
        if (turn === coverTurn) draw(front, image);
        image.close();
    } catch {
        // 표지만 읽지 못한 경우에는 공통 뒷면을 유지한다.
    }
}

async function prepare() {
    try {
        backArt = await loadArt(back);
        for (const angle of [-30, 30, -15, 15, 0]) {
            const card = paint(backArt, 620);
            card.style.setProperty("--angle", angle + "deg");
            byId("fan").append(card);
        }
        byId("shuffle").disabled = false;
        await showCover();
    } catch {
        error("카드 그림을 불러오지 못했어요. 페이지를 새로고침해 주세요.");
    }
}

const packs = {
    all: deck,
    major: deck.filter(c => c.id.startsWith("major-")),
    minor: deck.filter(c => !c.id.startsWith("major-")),
};
for (const radio of document.querySelectorAll("#decks input")) {
    const cards = packs[radio.value];
    radio.disabled = !cards.length;
    radio.nextElementSibling.querySelector("b").textContent = cards.length + "장";
    radio.onchange = () => { configure(); showCover(); };
}
for (const count of [1, 3, 5, 10]) {
    const button = document.createElement("button");
    button.type = "button";
    button.value = count;
    button.textContent = count + "장";
    button.onclick = () => { amount.value = count; configure(); };
    byId("quick").append(button);
}

function configure() {
    pool = packs[document.querySelector("#decks :checked").value];
    amount.max = pool.length;
    amount.value = Math.min(pool.length, Math.max(1, Math.round(amount.valueAsNumber || 1)));
    byId("less").disabled = amount.valueAsNumber <= 1;
    byId("more").disabled = amount.valueAsNumber >= pool.length;
    for (const button of byId("quick").children) {
        button.disabled = Number(button.value) > pool.length;
        button.setAttribute("aria-pressed", button.value === amount.value);
    }
}

byId("less").onclick = () => { amount.stepDown(); configure(); };
byId("more").onclick = () => { amount.stepUp(); configure(); };
amount.onchange = configure;

function shuffled(cards) {
    const result = cards.slice();
    for (let i = result.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [result[i], result[j]] = [result[j], result[i]];
    }
    return result;
}

function rowLimit() {
    return innerWidth <= 600 ? 9 : innerWidth <= 1080 ? 16 : 26;
}

function arrange() {
    const rows = byId("rows");
    perRow = rowLimit();
    const count = Math.ceil(slots.length / perRow);
    const size = Math.ceil(slots.length / count);
    rows.replaceChildren();
    rows.style.setProperty("--rows", count);
    rows.style.setProperty("--gaps", Math.max(1, size - 1));
    for (let start = 0; start < slots.length; start += size) {
        const row = document.createElement("div");
        row.className = "row";
        row.append(...slots.slice(start, start + size));
        rows.append(row);
    }
    bend();
}

// 손으로 펼친 것처럼 각 줄을 완만한 호로 휜다.
function bend() {
    const rows = [...byId("rows").children];
    for (const row of rows) {
        const cards = [...row.children];
        const width = cards.reduce((sum, card) => sum + card.offsetWidth, 0);
        const sag = Math.min(width * .035, rows.length === 1 ? 46 : 22);
        cards.forEach((card, i) => {
            const t = cards.length > 1 ? i / (cards.length - 1) * 2 - 1 : 0;
            card.style.setProperty("--sag", (sag * t * t).toFixed(1) + "px");
            card.style.setProperty("--tilt", (4 * sag / width * t).toFixed(4) + "rad");
        });
    }
}

function resizeRows() {
    if (byId("picking").hidden || byId("picking").inert) return;
    if (rowLimit() === perRow) bend(); else arrange();
}
addEventListener("resize", resizeRows);

function toggleSelection(index) {
    const position = selected.indexOf(index);
    if (position === -1) selected.push(index);
    else selected.splice(position, 1);
    updateSelection();
}

function pickedItem(index, position) {
    const slot = slots[index];
    const item = document.createElement("li");
    const button = document.createElement("button");
    const number = document.createElement("b");
    number.textContent = index + 1;
    button.append(paint(backArt, 100), number);
    button.title = "선택 취소";
    button.setAttribute("aria-label", (index + 1) + "번 카드 선택 취소");
    const highlight = active => {
        button.classList.toggle("highlight", active);
        slot.classList.toggle("highlight", active);
        number.textContent = active ? "×" : index + 1;
    };
    button.onpointerenter = e => { if (e.pointerType !== "touch") highlight(true); };
    button.onpointerleave = () => highlight(button.matches(":focus-visible"));
    button.onfocus = () => { if (button.matches(":focus-visible")) highlight(true); };
    button.onblur = () => highlight(false);
    button.onclick = e => {
        toggleSelection(index);
        if (e.detail === 0) {
            const buttons = byId("picked").querySelectorAll("button");
            (buttons[position] || buttons[position - 1] || slot).focus();
        }
    };
    item.append(button);
    return item;
}

function updateSelection() {
    const full = selected.length === limit;
    byId("progress").textContent = selected.length + " / " + limit;
    const list = byId("picked");
    const added = selected.length > list.querySelectorAll("button").length;
    const scrollLeft = list.scrollLeft;
    const blanks = limit > 10 ? Math.min(1, limit - selected.length) : limit - selected.length;
    list.replaceChildren(...selected.map(pickedItem), ...Array.from({length:blanks}, () => {
        const blank = document.createElement("li");
        blank.className = "empty";
        blank.setAttribute("aria-hidden", "true");
        return blank;
    }));
    list.scrollLeft = !added ? scrollLeft : limit > 10 ? list.scrollWidth
        : Math.max(0, list.children[selected.length - 1].offsetLeft - list.offsetLeft - list.clientWidth / 2);
    byId("clear").disabled = !selected.length;
    byId("random").disabled = full;
    byId("next").disabled = !full;
    for (const [i, slot] of slots.entries()) {
        const picked = selected.includes(i);
        slot.classList.remove("highlight");
        slot.setAttribute("aria-pressed", picked);
        slot.disabled = full && !picked;
    }
}

function shuffleOrder() {
    order = shuffled(pool).map(card => ({card, inverted: byId("reverse").checked && Math.random() < 0.5}));
}

function deal() {
    shuffleOrder();
    limit = amount.valueAsNumber;
    selected.length = 0;
    slots.length = 0;
    for (const index of order.keys()) {
        const slot = document.createElement("button");
        slot.className = "slot";
        slot.setAttribute("aria-label", (index + 1) + "번 카드");
        const number = document.createElement("span");
        number.textContent = index + 1;
        slot.append(number, paint(backArt, 300));
        slot.onclick = () => toggleSelection(index);
        slots.push(slot);
    }
    updateSelection();
    show("picking");
    arrange();
    if (!reduced.matches) {
        for (const [i, slot] of slots.entries()) {
            slot.lastChild.animate([{opacity:0, transform:"translate(-60px,34px) rotate(-9deg)"}, {opacity:1, transform:"none"}],
                {duration:380, delay:i * 8, fill:"backwards", easing:"cubic-bezier(.2,.8,.3,1)"});
        }
    }
}

async function shuffle() {
    const current = ++round;
    const fan = byId("fan");
    const front = fan.lastElementChild;
    byId("options").inert = true;
    coverTurn++;
    if (!reduced.matches) {
        await front.animate([{transform:"none"}, {transform:"scaleX(0) scaleY(1.04)"}], {duration:170, easing:"ease-in"}).finished;
        draw(front, backArt);
        await front.animate([{transform:"scaleX(0) scaleY(1.04)"}, {transform:"none"}], {duration:190, easing:"ease-out"}).finished;
        await Promise.all(Array.from(fan.children, (canvas, i) => canvas.animate([
            {}, {transform:"rotate(0deg)"}, {transform:"translateX(" + (i % 2 ? 58 : -58) + "%) rotate(6deg)"},
            {transform:"rotate(0deg)"}, {transform:"translateX(" + (i % 2 ? -42 : 42) + "%) rotate(-5deg)"},
            {transform:"rotate(0deg)"},
        ], {duration:950, easing:"ease-in-out", fill:"forwards"}).finished));
    }
    byId("options").inert = false;
    if (current === round) deal();
    for (const animation of fan.getAnimations({subtree:true})) animation.cancel();
}

byId("options").onsubmit = e => {
    e.preventDefault();
    if (backArt && !byId("options").inert) shuffle();
};
byId("random").onclick = () => {
    const remaining = order.map((_, i) => i).filter(i => !selected.includes(i));
    selected.push(...shuffled(remaining).slice(0, limit - selected.length));
    updateSelection();
};

function refreshReading() {
    const remaining = byId("spread").querySelectorAll(".hidden-card").length;
    byId("instruction").textContent = remaining ? "카드를 눌러 한 장씩 공개하세요" : "카드를 누르면 크게 볼 수 있어요";
    byId("reveal").hidden = !remaining;
    byId("prompt").hidden = remaining > 0;
}

const GUIDE = `당신은 타로 마스터입니다.
제공된 질문과 타로카드를 라이더 웨이트 체계에 따라 해석해 주세요.
카드의 정방향·역방향과 뽑은 순서를 반영하고, 제공되지 않은 카드는 추가하지 마세요.
각각의 새로운 리딩은 독립적으로 해석하고, 해석이 끝나면 다음 질문을 받아 주세요.
보고 싶은 운세가 비어 있으면 해석하기 전에 먼저 물어봐 주세요.`;

function readingText() {
    const question = byId("question").value.trim().replace(/\s+/g, " ");
    const drawn = selected.map((index, i) => {
        const {card, inverted} = order[index];
        return `${i + 1}. ${card.name} (${card.english}) / ${inverted ? "역방향" : "정방향"}`;
    });
    return ["[새 리딩]", `보고 싶은 운세: ${question}`, "뽑은 카드:", ...drawn].join("\n");
}

function clearCopied() {
    byId("copyStatus").textContent = "이어서 볼 때는 같은 대화에 카드만 붙여 넣으세요.";
    byId("copyText").hidden = true;
}

async function copyPrompt(text) {
    clearCopied();
    try {
        await navigator.clipboard.writeText(text);
        byId("copyStatus").textContent = "복사했어요. AI 대화창에 붙여 넣으세요.";
    } catch {
        // 브라우저가 자동 복사를 막으면 직접 복사할 수 있게 내용을 선택해 둔다.
        byId("copyStatus").textContent = "자동으로 복사하지 못했어요. 아래 내용을 직접 복사해 주세요.";
        byId("copyText").value = text;
        byId("copyText").hidden = false;
        byId("copyText").select();
    }
}
byId("copyAll").onclick = () => copyPrompt(GUIDE + "\n\n" + readingText());
byId("copyCards").onclick = () => copyPrompt(readingText());
byId("question").oninput = clearCopied;

function label(target, {card, inverted}) {
    target.replaceChildren(card.name);
    if (inverted) {
        const tag = document.createElement("i");
        tag.className = "flipped";
        tag.style.fontStyle = "normal";
        tag.textContent = "역방향";
        target.append(tag);
    }
}

async function reveal(button) {
    if (!button.classList.contains("hidden-card") || button.disabled) return;
    const current = round;
    const drawn = order[button.dataset.index];
    button.disabled = true;
    try {
        const image = await loadArt(drawn.card);
        if (current !== round) { image.close(); return; }
        const face = paint(image, limit > 12 ? 460 : 896, drawn.inverted);
        image.close();
        const turn = degree => ({transform:`perspective(900px) rotateY(${degree}deg)`});
        if (!reduced.matches) {
            await button.firstChild.animate([turn(0), turn(90)], {duration:190, easing:"ease-in", fill:"forwards"}).finished;
            if (current !== round) return;
            face.animate([turn(-90), turn(0)], {duration:320, easing:"cubic-bezier(.2,.8,.3,1.2)"});
        }
        button.firstChild.replaceWith(face);
        label(button.lastChild, drawn);
        button.classList.remove("hidden-card");
        button.classList.add("open");
        button.onclick = () => enlarge(button);
        refreshReading();
        if (byId("zoom").open) updateNavigation();
    } catch {
        if (current === round) error("그림을 불러오지 못했어요. 카드를 다시 누르거나 새로고침해 주세요.");
    } finally {
        button.disabled = false;
    }
}

// 확대 화면: 공개한 카드끼리 앞뒤로 넘겨 볼 수 있다.
let zoomed;
const neighbour = step => {
    const opened = [...byId("spread").querySelectorAll(".open")];
    return opened[opened.indexOf(zoomed) + step];
};
function updateNavigation() {
    byId("prev").disabled = !neighbour(-1);
    byId("following").disabled = !neighbour(1);
}
function enlarge(button) {
    if (!button) return;
    zoomed = button;
    const face = button.firstChild;
    byId("large").replaceChildren(paint(face, face.width));
    label(byId("caption"), order[button.dataset.index]);
    updateNavigation();
    if (!byId("zoom").open) { byId("zoom").showModal(); byId("close").focus({focusVisible:false}); }
}
byId("prev").onclick = () => enlarge(neighbour(-1));
byId("following").onclick = () => enlarge(neighbour(1));
byId("zoom").onkeydown = e => {
    if (e.key === "ArrowLeft") enlarge(neighbour(-1));
    if (e.key === "ArrowRight") enlarge(neighbour(1));
};
byId("large").onclick = byId("close").onclick = () => byId("zoom").close();
byId("zoom").onclick = e => { if (e.target === byId("zoom")) byId("zoom").close(); };

byId("next").onclick = () => {
    const spread = byId("spread");
    const columns = limit <= 6 ? limit : limit <= 8 ? 4 : limit <= 10 ? 5 : limit <= 24 ? 6 : 8;
    spread.style.setProperty("--columns", columns);
    spread.classList.toggle("many", limit > 6);
    spread.replaceChildren(...selected.map((index, i) => {
        const button = document.createElement("button");
        button.className = "draw hidden-card";
        button.dataset.index = index;
        const caption = document.createElement("span");
        caption.textContent = (index + 1) + "번";
        button.append(paint(backArt, limit > 12 ? 320 : 640), caption);
        button.onclick = () => reveal(button);
        if (!reduced.matches) button.animate([{opacity:0, transform:"translateY(70px) scale(.9)"}, {opacity:1, transform:"none"}],
            {duration:520, delay:Math.min(i * 90, 1200), fill:"backwards", easing:"cubic-bezier(.2,.8,.3,1)"});
        return button;
    }));
    byId("reveal").disabled = false;
    byId("question").value = "";
    clearCopied();
    show("reading");
    refreshReading();
};

byId("reveal").onclick = async () => {
    const current = round;
    byId("error").hidden = true;
    byId("reveal").disabled = true;
    const pending = [...document.querySelectorAll(".hidden-card")];
    const size = pending.length > 12 ? 4 : 1;
    const turning = [];
    for (let i = 0; i < pending.length && current === round; i += size) {
        const group = pending.slice(i, i + size).map(reveal);
        turning.push(...group);
        await (size > 1 ? Promise.all(group) : wait(reduced.matches ? 0 : 190));
    }
    await Promise.all(turning);
    if (current === round) byId("reveal").disabled = false;
};
byId("reset").onclick = () => {
    round++;
    byId("rows").replaceChildren();
    slots.length = 0;
    byId("spread").replaceChildren();
    show("setup");
    showCover();
};

function clearSelection() {
    // 공개 중인 요청은 무시하고 기존 번호와 카드 방향을 그대로 둔다.
    round++;
    selected.length = 0;
    byId("spread").replaceChildren();
    byId("large").replaceChildren();
    updateSelection();
    if (byId("picking").hidden) {
        show("picking");
        arrange();
    }
}

async function reshuffle() {
    const table = byId("picking");
    if (table.inert) return;
    clearSelection();
    shuffleOrder();
    if (reduced.matches) return;

    // 번호와 버튼 위치는 고정하고, 뒷면만 모아 두 묶음으로 섞는다.
    const rows = byId("rows");
    rows.getAnimations({subtree:true}).forEach(animation => animation.cancel());
    table.inert = true;
    try {
        const bounds = rows.getBoundingClientRect();
        const bottom = byId("dock").getBoundingClientRect().top;
        const centerX = bounds.left + bounds.width / 2;
        const centerY = (Math.max(0, bounds.top) + Math.min(bounds.bottom, bottom)) / 2;
        const cards = slots.map(slot => slot.querySelector("canvas"));
        const positions = cards.map(card => card.getBoundingClientRect());
        await Promise.allSettled(cards.map((card, i) => {
            const rect = positions[i];
            const tilt = parseFloat(slots[i].style.getPropertyValue("--tilt")) || 0;
            const x = centerX - rect.left - rect.width / 2;
            const y = centerY - rect.top - rect.height / 2;
            // 휘어진 줄의 기울기만큼 되돌려 한 점에 모은다.
            const dx = x * Math.cos(tilt) + y * Math.sin(tilt);
            const dy = y * Math.cos(tilt) - x * Math.sin(tilt);
            const side = i % 2 ? 1 : -1;
            const stack = (offset, shift, angle) => ({
                offset,
                transform: `translate(${dx + rect.width * shift * side}px, ${dy}px) rotate(${angle * side - tilt * 57.3}deg)`,
                easing: "ease-in-out",
            });
            return card.animate([
                {transform:"none", easing:"ease-in-out"},
                stack(0.29, 0, 0), stack(0.43, 0.58, 6), stack(0.58, -0.4, -5), stack(0.71, 0, 0),
                {transform:"none"},
            ], 1250).finished;
        }));
    } finally {
        table.inert = false;
        resizeRows();
    }
}

byId("clear").onclick = clearSelection;
byId("reshuffle").onclick = byId("again").onclick = reshuffle;
if (document.fullscreenEnabled) {
    byId("fullscreen").hidden = false;
    byId("fullscreen").onclick = async () => {
        try {
            if (document.fullscreenElement) await document.exitFullscreen();
            else await document.documentElement.requestFullscreen();
        } catch {
            error("이 브라우저에서는 전체 화면으로 전환할 수 없어요.");
        }
    };
    document.onfullscreenchange = () => {
        const text = document.fullscreenElement ? "전체 화면 종료" : "전체 화면";
        byId("fullscreen").setAttribute("aria-label", text);
        byId("fullscreen").title = text;
    };
}
configure();
prepare();
