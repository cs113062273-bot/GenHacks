import {chromium} from "playwright";
import {readFile, mkdir} from "node:fs/promises";
import {preview} from "vite";
import assert from "node:assert/strict";
import {request} from "../contracts/wire.ts";
import {lab} from "../src/lab.ts";
import evidence from "../docs/evidence/seed-271/receipts.json" with {type:"json"};
const server=await preview({preview:{host:"127.0.0.1",port:5412,strictPort:true}});
const browser=await chromium.launch({channel:"chrome"});
try{
 const p=await browser.newPage({viewport:{width:1440,height:900}});
 const failures=[];
 p.on("pageerror",e=>failures.push(e.message));
 await p.route("**/api/v1/**",r=>r.fulfill({status:503,json:{message:"Offline test"}}));
 const view=async(name)=>{
   await p.mouse.move(1,1);
   await p.waitForTimeout(320);
   await p.screenshot({path:".work/"+name+".png"});
   assert.ok(await p.evaluate(()=>document.body.scrollWidth<=innerWidth));
 };
 const click=name=>p.getByRole("button",{name,exact:true}).click();
 const save=async name=>{
  const [f]=await Promise.all([p.waitForEvent("download"),click(name)]);
  return JSON.parse(await readFile(await f.path(),"utf8"));
 };
 await mkdir(".work",{recursive:true});
 await p.goto("http://127.0.0.1:5412/");
 await click("Preview recovery");
 await p.locator(".panelFoot .primary:enabled").click();
 await p.locator(".pairDots button:enabled").first().waitFor();
 const slider=p.getByRole("slider",{name:"Stress level"});
 await slider.press("Home");
 await p.getByText("24 new draws · Step 0").waitFor();
 await p.locator(".pairDots button:enabled").first().click();
 await slider.press("End");
 await p.locator(".pairDots button").nth(22).click();
 await p.getByText("3 → 22 pass").waitFor();
 for(const [width,height] of [[1280,720],[1920,1080],[1440,900]]){
  await p.setViewportSize({width,height});
  await view("break-"+width);
  assert.ok(await p.locator(".pairDots i").first().evaluate(e=>e.offsetWidth>6));
  assert.ok(await p.locator(".repair .primary").evaluate(e=>e.getBoundingClientRect().bottom<innerHeight));
 }
 const receipt=await save("Export paired simulation");
 assert.equal(receipt.pairs.length,24);
 assert.equal(receipt.selected,23);
 const replay=lab.parse(receipt.config);
 await p.locator(".repair .primary").click();
 await click("Measure on local services");
 await p.getByText("Runner offline").waitFor();
 const sent=request.parse(await save("Export run request"));
 assert.deepEqual(sent,evidence[0].report.request);
 assert.deepEqual(sent.tuning,replay.policy);
 assert.deepEqual(sent.input,replay.input);
 await p.getByText("Recorded HTTP trials · Matches your plan").waitFor();
 await p.locator(".workerChoices button").nth(1).click();
 await p.getByText("Measured 94.95%").waitFor();
 await click("#225");
 await p.getByText("436.1 ms").waitFor();
 await view("verify-1440");
 await p.locator(".workerChoices button").last().click();
 await p.getByText("Measured 95.87%").waitFor();
 assert.deepEqual(await save("Download measured orders"),evidence);
 await p.setViewportSize({width:1280,height:720});
 await view("verify-1280");
 await click("Open the 12-worker replay in simulation");
 await p.getByText("12 workers",{exact:true}).first().waitFor();
 const saved=await p.evaluate(()=>JSON.parse(sessionStorage.workspace));
 assert.equal(saved.policy.pay,12);
 assert.equal(saved.settings.budget,8);
 await p.reload();
 await p.getByText("12 workers",{exact:true}).first().waitFor();
 assert.deepEqual(failures,[]);
 console.log("Offline counterexample, paired evidence, settings, measured orders, adoption and reload passed.");
}finally{
 await browser.close();
 await server.close();
}
