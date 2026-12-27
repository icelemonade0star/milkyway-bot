"use strict";

const el = id => document.getElementById(id);
const deck = JSON.parse(el("deck").textContent);
const editor = el("editor");
const importer = el("importer");
const form = el("editForm");
const back = JSON.parse(el("back").textContent);
const assets = [...deck, back];
el("editBack").onclick = () => edit(back);
const imageURL = card => "/operator/tarot/images/" + card.id + "?version=" + card.version;
let group = "";
let selected;
let batch = [];
let busy = false;
const previews = [];

function node(tag, content, className) {
    const item = document.createElement(tag);
    item.textContent = content;
    if (className) item.className = className;
    return item;
}

function picture(card, url) {
    if (url || card.image) {
        const img = document.createElement("img");
        img.alt = card.name;
        img.loading = "lazy";
        img.src = url || imageURL(card);
        img.onerror = () => img.replaceWith(node("span", "미리보기 오류", "blank"));
        return img;
    }
    const [suit, number] = card.id.split("-");
    const back = node("span", "", "blank " + suit);
    back.append(node("b", "✧"), node("small", number || "공통 뒷면"));
    return back;
}

const inactiveFronts = () => deck.filter(card => card.image && !card.active);
const activateAll = el("activateAll");
activateAll.onclick = async () => {
    const targets = inactiveFronts();
    if (!targets.length || !window.confirm(
        "검색·분류와 관계없이 덱 전체에서 이미지가 있는 비활성 앞면 " + targets.length +
        "장을 활성화할까요? 공개 중인 덱에는 즉시 표시됩니다."
    )) return;
    const main = document.querySelector("main");
    main.inert = true;
    try {
        const versions = Object.fromEntries(targets.map(card => [card.id, card.version]));
        const response = await fetch("/operator/tarot/activate", {
            method: "POST",
            headers: {"X-Operator-Request": "1", "Content-Type": "application/json"},
            body: JSON.stringify({versions}),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "활성화하지 못했어요.");
        for (const row of result) Object.assign(deck.find(card => card.id === row.id), row);
        render();
    } catch (error) {
        window.alert(error.message);
    } finally {
        main.inert = false;
    }
};

function render() {
    const pending = inactiveFronts().length;
    activateAll.disabled = !pending;
    activateAll.textContent = "앞면 일괄 활성화 (" + pending + "장)";
    const query = el("query").value.trim().toLowerCase();
    const status = el("missing").value;
    const gallery = el("gallery");
    gallery.replaceChildren();
    el("imageCount").textContent = deck.filter(c => c.image).length + " / " + deck.length;
    el("editBack").textContent = !back.image ? "뒷면 등록" : back.active ? "공개 중 · 수정" : "비공개 · 수정";
    el("activeCount").textContent = deck.filter(c => c.active && c.image).length + " / " + deck.length;
    for (const card of deck) {
        if (group && !card.id.startsWith(group + "-")) continue;
        if (![card.name, card.english, card.id].join(" ").toLowerCase().includes(query)) continue;
        if ((status === "image" && card.image) ||
            (status === "off" && card.active)) continue;
        const item = node("button", "", "card");
        const state = !card.image ? "이미지 없음" : "등록 완료";
        item.append(picture(card), node("strong", card.name),
            node("small", (card.active ? "활성" : "비활성") + " · " + state));
        item.onclick = () => edit(card);
        gallery.append(item);
    }
    el("count").textContent = "카드 " + gallery.childElementCount + "장";
    el("empty").hidden = gallery.childElementCount > 0;
}

el("groups").onclick = event => {
    const target = event.target.closest("button");
    if (!target) return;
    group = target.dataset.group;
    for (const button of el("groups").children) button.setAttribute("aria-pressed", button === target);
    render();
};
el("query").oninput = render;
el("missing").onchange = render;

function setBusy(value) {
    busy = value;
    document.querySelectorAll("dialog button, dialog input").forEach(item => item.disabled = value);
}

function previewURL(file) {
    const url = URL.createObjectURL(file);
    previews.push(url);
    return url;
}

for (const dialog of [editor, importer]) {
    dialog.oncancel = e => { if (busy) e.preventDefault(); };
    dialog.querySelectorAll("[data-close]").forEach(button => button.onclick = () => dialog.close());
    dialog.onclose = () => {
        previews.splice(0).forEach(url => URL.revokeObjectURL(url));
        batch = [];
        el("queue").replaceChildren();
        el("single").value = "";
        el("batch").value = "";
    };
}

async function save(card, file, fields) {
    const url = file ? imageURL(card) : "/operator/tarot/" + card.id;
    const response = await fetch(url, {
        method: file ? "PUT" : "PATCH",
        headers: {"X-Operator-Request": "1", "Content-Type": file ? file.type : "application/json"},
        body: file || JSON.stringify({...fields, version: card.version}),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok || result.id !== card.id) {
        throw new Error(result.error || result.detail || "저장하지 못했어요. 로그인과 파일 크기를 확인하세요.");
    }
    Object.assign(card, result);
}

function edit(card) {
    selected = card;
    el("editTitle").textContent = card.name + " · " + card.id;
    el("editError").textContent = "";
    el("preview").replaceChildren(picture(card));
    el("fileNote").textContent = "세로 2:3 · 최대 5 MiB";
    for (const key of ["name", "english"]) {
        const input = form.elements.namedItem(key);
        input.value = card[key];
        input.closest("label").hidden = card === back;
    }
    el("activeLabel").textContent = card === back ? "타로 뽑기 화면 공개 (로그인 없이 이용)" : "카드 활성화";
    const first = card !== back && !card.image;
    el("firstUpload").hidden = !first;
    el("active").closest("label").hidden = first;
    el("active").checked = card.active;
    editor.showModal();
}

function validateFile(file) {
    if (!/\.(png|jpe?g|webp)$/i.test(file.name)) return "지원하지 않는 파일";
    if (!file.size || file.size > 5 * 1024 * 1024) return "빈 파일 또는 5 MiB 초과";
    return "";
}

el("replace").onclick = () => el("single").click();
el("single").onchange = () => {
    const file = el("single").files[0];
    const error = file && validateFile(file);
    if (error) el("single").value = "";
    el("preview").replaceChildren(picture(selected, file && !error ? previewURL(file) : null));
    el("fileNote").textContent = error || file?.name || "세로 2:3 · 최대 5 MiB";
};

form.onsubmit = async event => {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(form));
    fields.active = el("active").checked;
    if (!fields.name.trim() || !fields.english.trim()) {
        el("editError").textContent = "한글과 영문 이름을 입력하세요.";
        return;
    }
    const file = el("single").files[0];
    if (file && selected !== back && !selected.image) fields.active = true;
    if (fields.active && !file && !selected.image) {
        el("editError").textContent = "이미지를 먼저 선택하세요.";
        return;
    }
    let uploaded = false;
    setBusy(true);
    try {
        if (file) {
            await save(selected, file);
            uploaded = true;
            el("single").value = "";
        }
        if (Object.keys(fields).some(key => fields[key] !== selected[key])) await save(selected, null, fields);
        editor.close();
    } catch (error) {
        el("editError").textContent = (uploaded ? "이미지는 등록됐어요. " : "") + error.message;
    } finally {
        setBusy(false);
        render();
    }
};

el("choose").onclick = () => el("batch").click();
el("batch").onchange = () => {
    const files = Array.from(el("batch").files);
    if (!files.length) return;
    importer.showModal();
    el("send").disabled = true;
    el("send").textContent = "등록 시작";
    if (files.length > assets.length) {
        el("progress").textContent = "한 번에 최대 " + assets.length + "장까지 선택하세요.";
        return;
    }
    const keys = files.map(file => file.name.replace(/\.[^.]+$/, "").toLowerCase());
    files.forEach((file, i) => {
        const card = assets.find(c => c.id === keys[i]);
        const error = validateFile(file) || (!card && "파일명 불일치") ||
            (keys.indexOf(keys[i]) !== keys.lastIndexOf(keys[i]) && "중복된 카드");
        const item = node("li", "");
        const message = node("span", error || (card.image ? "교체 예정" : "신규"), error ? "bad" : "");
        if (!error) {
            batch.push({file, card, message});
            item.append(picture(card, previewURL(file)));
        }
        item.append(node("span", file.name + (card ? " → " + card.name : "")), message);
        el("queue").append(item);
    });
    const missing = deck.filter(c => !c.image && !batch.some(row => row.card === c));
    const replacing = batch.filter(row => row.card.image).length;
    el("progress").textContent = "등록 대상 " + batch.length + "장 (교체 " + replacing + "장) · 제외 " +
        (files.length - batch.length) + "장 · 등록 후 이미지 없음 " + missing.length + "장";
    el("send").disabled = !batch.length;
};

el("send").onclick = async () => {
    setBusy(true);
    const failed = [];
    for (const [i, row] of batch.entries()) {
        el("progress").textContent = (i + 1) + " / " + batch.length + " 처리 중";
        row.message.textContent = "등록 중";
        try {
            await save(row.card, row.file);
            row.message.textContent = "완료";
            row.message.className = "ok";
        } catch (error) {
            failed.push(row);
            row.message.textContent = error.message;
            row.message.className = "bad";
        }
    }
    el("progress").textContent = "등록 완료 " + (batch.length - failed.length) + "장 · 실패 " + failed.length + "장";
    batch = failed;
    setBusy(false);
    el("send").textContent = "실패한 카드만 재시도";
    el("send").disabled = !failed.length;
    render();
};
render();
