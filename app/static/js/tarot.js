"use strict";

const byId = id => document.getElementById(id);
const {deck, back} = JSON.parse(byId("data").textContent);
const amount = byId("amount");
const smallScreen = matchMedia("(max-width:780px)");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const slots = [];
const selected = [];
let backArt;
let pool;
let order;
let limit;
let round = 0;

function show(id) {
    for (const view of ["setup", "picking", "reading"]) byId(view).hidden = view !== id;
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

function paint(image, width, inverted = false) {
    const canvas = document.createElement("canvas");
    canvas.width = Math.min(width, image.width);
    canvas.height = canvas.width * 1.5;
    const ctx = canvas.getContext("2d");
    if (inverted) ctx.setTransform(-1, 0, 0, -1, canvas.width, canvas.height);
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    return canvas;
}

async function prepare() {
    try {
        backArt = await loadArt(back);
        for (const angle of [-24, 24, -12, 12, 0]) {
            const card = paint(backArt, 480);
            card.style.setProperty("--angle", angle + "deg");
            byId("fan").append(card);
        }
        byId("shuffle").disabled = false;
    } catch {
        error("뒷면을 불러오지 못했어요. 페이지를 새로고침해 주세요.");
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
    radio.nextElementSibling.querySelector("b").textContent = cards.length;
    radio.onchange = configure;
}

function configure() {
    const radio = document.querySelector("#decks :checked");
    pool = packs[radio.value];
    amount.max = pool.length;
    amount.value = Math.min(pool.length, Math.max(1, Math.round(amount.valueAsNumber || 1)));
    byId("less").disabled = amount.valueAsNumber <= 1;
    byId("more").disabled = amount.valueAsNumber >= pool.length;
    byId("deckName").textContent = radio.nextElementSibling.textContent + "장";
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

function arrange() {
    const rows = byId("rows");
    rows.replaceChildren();
    const max = smallScreen.matches ? 9 : 26;
    const count = Math.ceil(slots.length / max);
    const size = Math.ceil(slots.length / count);
    rows.style.setProperty("--rows", count);
    rows.style.setProperty("--gaps", Math.max(1, size - 1));
    for (let start = 0; start < slots.length; start += size) {
        const row = document.createElement("div");
        row.className = "row";
        row.append(...slots.slice(start, start + size));
        rows.append(row);
    }
}

smallScreen.onchange = () => { if (!byId("picking").hidden) arrange(); };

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
    button.textContent = index + 1;
    button.setAttribute("aria-label", (index + 1) + "번 카드 선택 취소");
    const highlight = active => {
        button.classList.toggle("highlight", active);
        slot.classList.toggle("highlight", active);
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
    const added = selected.length > list.childElementCount;
    const scrollTop = list.scrollTop;
    list.replaceChildren(...selected.map(pickedItem));
    list.scrollTop = added ? list.scrollHeight : scrollTop;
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
    byId("position").textContent = "";
    for (const index of order.keys()) {
        const slot = document.createElement("button");
        slot.className = "slot";
        slot.setAttribute("aria-label", (index + 1) + "번 카드");
        const number = document.createElement("span");
        number.textContent = index + 1;
        slot.append(number, paint(backArt, 224));
        slot.onpointerenter = slot.onfocus = () => { byId("position").textContent = number.textContent; };
        slot.onpointerleave = slot.onblur = () => {
            const position = byId("position");
            if (position.textContent === number.textContent) position.textContent = "";
        };
        slot.onclick = () => toggleSelection(index);
        slots.push(slot);
    }
    updateSelection();
    arrange();
    show("picking");
    if (!reduced.matches) {
        for (const [i, slot] of slots.entries()) {
            slot.animate([{opacity:0, transform:"translate(-36px,12px)"}, {opacity:1, transform:"none"}],
                {duration:230, delay:i * 6, fill:"backwards"});
        }
    }
}

async function shuffle() {
    const current = ++round;
    byId("options").inert = true;
    if (!reduced.matches) {
        await Promise.all(Array.from(byId("fan").children, (canvas, i) => canvas.animate([
            {}, {transform:"rotate(0deg)"}, {transform:"translateX(" + (i % 2 ? 55 : -55) + "%) rotate(5deg)"},
            {transform:"rotate(0deg)"}, {transform:"translateX(" + (i % 2 ? -38 : 38) + "%) rotate(-4deg)"},
            {transform:"rotate(0deg)"},
        ], {duration:850, easing:"ease-in-out"}).finished));
    }
    byId("options").inert = false;
    if (current === round) deal();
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
}

async function reveal(button) {
    if (!button.classList.contains("hidden-card") || button.disabled) return;
    const current = round;
    const {card, inverted} = order[button.dataset.index];
    const title = card.name + (inverted ? " · 역방향" : "");
    button.disabled = true;
    if (!byId("reveal").disabled) byId("error").hidden = true;
    try {
        const image = await loadArt(card);
        if (current !== round) { image.close(); return; }
        const face = paint(image, limit > 10 ? 360 : 768, inverted);
        image.close();
        if (!reduced.matches) {
            await button.firstChild.animate([{transform:"rotateY(0)"}, {transform:"rotateY(90deg)"}], 140).finished;
            if (current !== round) return;
            face.animate([{transform:"rotateY(-90deg)"}, {transform:"rotateY(0)"}], 180);
        }
        button.firstChild.replaceWith(face);
        button.lastChild.textContent = title;
        button.classList.remove("hidden-card");
        button.onclick = () => {
            byId("large").replaceChildren(paint(face, face.width));
            byId("caption").textContent = title;
            byId("zoom").showModal();
        };
        refreshReading();
    } catch {
        if (current === round) error("그림을 불러오지 못했어요. 카드를 다시 누르거나 새로고침해 주세요.");
    } finally {
        button.disabled = false;
    }
}

byId("next").onclick = () => {
    const spread = byId("spread");
    spread.style.setProperty("--columns", Math.min(6, limit));
    for (const index of selected) {
        const button = document.createElement("button");
        button.className = "draw hidden-card";
        button.dataset.index = index;
        const label = document.createElement("span");
        label.textContent = (index + 1) + "번";
        button.append(paint(backArt, limit > 10 ? 260 : 540), label);
        button.onclick = () => reveal(button);
        spread.append(button);
    }
    byId("reveal").disabled = false;
    show("reading");
    refreshReading();
};

byId("reveal").onclick = async () => {
    const current = round;
    byId("error").hidden = true;
    byId("reveal").disabled = true;
    const pending = Array.from(document.querySelectorAll(".hidden-card"));
    for (let i = 0; i < pending.length && current === round; i += 4) {
        await Promise.all(pending.slice(i, i + 4).map(reveal));
    }
    if (current === round) byId("reveal").disabled = false;
};
byId("large").onclick = byId("close").onclick = () => byId("zoom").close();
byId("reset").onclick = () => {
    round++;
    byId("rows").replaceChildren();
    slots.length = 0;
    byId("spread").replaceChildren();
    show("setup");
};
function clearSelection() {
    // 공개 중인 요청은 무시하고 기존 번호와 카드 방향을 그대로 둔다.
    round++;
    selected.length = 0;
    byId("position").textContent = "";
    byId("spread").replaceChildren();
    byId("large").replaceChildren();
    updateSelection();
    if (byId("picking").hidden) {
        arrange();
        show("picking");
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
        const bottom = smallScreen.matches ? table.querySelector("aside").getBoundingClientRect().top : innerHeight;
        const centerX = bounds.left + bounds.width / 2;
        const centerY = (Math.max(0, bounds.top) + Math.min(bounds.bottom, bottom)) / 2;
        const cards = slots.map(slot => slot.querySelector("canvas"));
        const positions = cards.map(card => card.getBoundingClientRect());
        const moves = cards.map((card, i) => {
            const rect = positions[i];
            const dx = centerX - rect.left - rect.width / 2;
            const dy = centerY - rect.top - rect.height / 2;
            const side = i % 2 ? 1 : -1;
            const stack = (offset, shift, angle) => ({
                offset,
                transform: `translate(${dx + rect.width * shift * side}px, ${dy}px) rotate(${angle * side}deg)`,
                easing: "ease-in-out",
            });
            return card.animate([
                {transform:"none", easing:"ease-in-out"},
                stack(0.29, 0, 0), stack(0.43, 0.58, 6), stack(0.58, -0.4, -5), stack(0.71, 0, 0),
                {transform:"none"},
            ], 1150).finished;
        });
        await Promise.allSettled(moves);
    } finally {
        table.inert = false;
    }
}

byId("clear").onclick = byId("redraw").onclick = clearSelection;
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
        const label = document.fullscreenElement ? "전체 화면 종료" : "전체 화면";
        byId("fullscreen").setAttribute("aria-label", label);
        byId("fullscreen").title = label;
    };
}
configure();
prepare();
