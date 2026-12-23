"use strict";
// The card for Phone link, which page.js shows when Studio Lock has that part.

let openCode = null;                                    // the code this page asked for, as long as it can be used
let askedNumber = 0;                                    // the number the box on the screen must show

const phoneAct = (body, words) => act({ do: "phone", ...body }, words);

async function pair() {
  askedNumber = 1000 + crypto.getRandomValues(new Uint16Array(1))[0] % 9000;
  byId("phone-words").textContent = "Studio Lock asks on your screen. Click Yes there only if it shows the number " + askedNumber + ".";
  const said = await phoneAct({ what: "pair", number: askedNumber }, "");
  askedNumber = 0;
  if (said) drawCode(said);
}

function drawCode(said) {
  const border = 4, size = said.squares.length + 2 * border, paper = byId("phone-code").getContext("2d");
  paper.canvas.width = paper.canvas.height = size;
  paper.fillStyle = "#fff";
  paper.fillRect(0, 0, size, size);
  paper.fillStyle = "#000";
  said.squares.forEach((row, y) => row.forEach((dark, x) => dark && paper.fillRect(x + border, y + border, 1, 1)));
  openCode = said.code;
}

function phoneRow(one) {
  const isNew = Date.now() - new Date(one.paired) < 120000;
  const about = isNew ? "Paired just now. Not your phone? Forget it." :
    one.seen ? "last seen " + new Date(one.seen).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "not seen yet";
  return make("li", "", "", make("div", "", "top", make("b", one.name),
    button("Forget", "Forget " + one.name, () => phoneAct({ what: "forget", phone: one.id }, ""))),
  make("p", about, isNew ? "warn" : "more"));
}

function showPhones(link) {
  byId("phone").hidden = false;
  if (openCode !== link.open_code) openCode = null;     // used, closed, or it ran out
  byId("phone-code").hidden = !openCode;
  byId("phones").replaceChildren(...link.phones.map(phoneRow));
  if (askedNumber) return;
  byId("phone-words").textContent = link.why_not ? link.why_not + "." :
    openCode ? "Scan this with B7 Launcher (Connect to Studio Lock). It works once, for 10 minutes." :
      link.on ? "On: a paired phone finds this computer whenever it is on. There is nothing to keep open." :
        "Off. See what runs here on your phone, with B7 Launcher.";
  byId("phone-buttons").replaceChildren(...link.why_not && !link.on ? [] : [
    openCode ? button("Close the code", "Close the code", () => phoneAct({ what: "close", code: openCode }, "")) :
      button("Pair a phone", "Pair a phone", pair),
    ...link.on ? [button("Turn off", "Turn Phone link off", () => phoneAct({ what: "off" }, ""))] :
      link.phones.length ? [button("Turn on", "Turn Phone link on", () => phoneAct({ what: "on" }, YES))] : []]);
}

addEventListener("pagehide", () => {                    // the tab closes: nobody sees the code any more
  if (openCode) call("act", { do: "phone", what: "close", code: openCode }, { keepalive: true });
});
