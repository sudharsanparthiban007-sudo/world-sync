const publicHex = "b25df878c1af89c30dba7bace595774e005707b373b62d202e7dab5de10daa61";
const decode = s => Uint8Array.from(atob(s.replaceAll("-", "+").replaceAll("_", "/")), c=>c.charCodeAt(0));
const reply = status => new Response(null,{status,headers:{"Cache-Control":"no-store"}});
const PART=16*1024*1024;
async function expand(env, basis, body, size) {
  const view=new DataView(body);
  const count=view.getUint32(0);
  if(!count || count>128) throw Error("Invalid patch");
  const out=new Uint8Array(size), reads=new Map();
  let p=4, dest=0;
  for(let i=0;i<count;i++){
    let offset=view.getInt32(p), left=view.getUint32(p+4);
    p+=8;
    if(!left || dest+left>size || offset < -1) throw Error("Invalid span");
    if(offset===-1){
      out.set(new Uint8Array(body,p,left),dest);
      p+=left;
      dest+=left;
      continue;
    }
    while(left){
      const n=Math.floor(offset/PART), pos=offset%PART;
      const len=Math.min(left,PART-pos);
      if(!basis.parts[n]) throw Error("Invalid source");
      if(!reads.has(n)) reads.set(n,[]);
      reads.get(n).push([pos,len,dest]);
      left-=len; dest+=len; offset+=len;
    }
  }
  if(p!==body.byteLength || dest!==size || reads.size>3) throw Error("Invalid patch length");
  for(const [n,spans] of reads){
    const src=await env.SAVES.get(basis.op+"/"+(n+1)+"/"+basis.parts[n],"arrayBuffer");
    if(!src) throw Error("Base unavailable");
    for(const [offset,len,target] of spans) out.set(new Uint8Array(src,offset,len),target);
  }
  return out.buffer;
}
export default {
  async fetch(req, env, ctx) {
    let grant;
    try {
      const [body, sig] = new URL(req.url).pathname.slice(1).split(".");
      const key = await crypto.subtle.importKey("raw", Uint8Array.from(publicHex.match(/../g),x=>parseInt(x,16)), "Ed25519",false,["verify"]);
      if (!await crypto.subtle.verify("Ed25519",key,decode(sig),decode(body))) return reply(403);
      grant = JSON.parse(new TextDecoder().decode(decode(body)));
      if (grant.exp < Date.now()/1000 || req.method !== grant.method) return reply(403);
    } catch { return reply(403); }
    const {op,n,parts,size,upload} = grant;
    const id = (i,tag)=>op+"/"+i+"/"+tag;
    try {
      if(req.method==="PUT"){
        const length=Number(req.headers.get("content-length"));
        const patch=req.headers.get("X-WorldSync-Delta")==="1";
        if(!length || length>size || (patch && !grant.basis)) return reply(400);
        const bytes = patch ? await expand(env,grant.basis,await req.arrayBuffer(),size) : await req.arrayBuffer();
        if(bytes.byteLength!==size) return reply(400);
        let tag=grant.tag;
        if(upload){
          const result=await fetch(upload,{method:"PUT",body:bytes,redirect:"manual"});
          if(!result.ok) return reply(502);
          tag=(result.headers.get("etag")||"").replaceAll('"','');
          if(!/^[a-f0-9]{32,64}$/i.test(tag)) return reply(502);
        }
        await env.SAVES.put(id(n,tag),bytes);
        return reply(204);
      }
      if(req.method==="DELETE"){
        const keys=await env.SAVES.list({prefix:op+"/"});
        for(const key of keys.keys) await env.SAVES.delete(key.name);
        return reply(204);
      }
      if(req.method==="HEAD"){
        const keys=await env.SAVES.list({prefix:op+"/"});
        const names=new Set(keys.keys.map(k=>k.name));
        const pending=parts.flatMap((tag,i)=>tag&&!names.has(id(i+1,tag))?[i+1]:[]);
        const missing=[];
        // A list can lag a successful write. Check the exact key before retrying.
        for(let j=0;j<pending.length;j+=4){
          await Promise.all(pending.slice(j,j+4).map(async i=>{
            const item=await env.SAVES.get(id(i,parts[i-1]),"stream");
            if(item) await item.cancel();
            else missing.push(i);
          }));
        }
        return missing.length ? new Response(null,{status:404,headers:{"X-Missing":missing.join(",")}}):reply(200);
      }
      const query=new URL(req.url).searchParams;
      if(query.has("chunk")){
        const i=Number(query.get("chunk"));
        if(!Number.isInteger(i)||i<0||i>=parts.length) return reply(400);
        const part=await env.SAVES.get(id(i+1,parts[i]),"stream");
        if(!part) return reply(503);
        return new Response(part,{headers:{"Content-Type":"application/octet-stream","Cache-Control":"private, no-store"}});
      }
      if(query.has("ranges")){
        const n=Number(query.get("part"));
        const spans=query.get("ranges").split(",").map(Number);
        if(!Number.isInteger(n)||n<0||n>=parts.length||spans.length>256||spans.length%2) return reply(400);
        let end=0;
        for(let i=0;i<spans.length;i+=2){
          const start=spans[i],len=spans[i+1];
          if(!Number.isInteger(start)||!Number.isInteger(len)||start<end||len<=0||start+len>Math.min(PART,size-n*PART)) return reply(400);
          end=start+len;
        }
        const src=await env.SAVES.get(id(n+1,parts[n]),"arrayBuffer");
        if(!src) return reply(503);
        const slices=[];
        for(let i=0;i<spans.length;i+=2) slices.push(new Uint8Array(src,spans[i],spans[i+1]));
        return new Response(new Blob(slices),{headers:{"Cache-Control":"private, no-store"}});
      }
      if(req.method!=="GET") return reply(405);
      const stream=new FixedLengthStream(size);
      const sink=stream.writable;
      const pump=async()=>{
        // Open the next streams while forwarding this one, retaining byte order.
        const pending=[];
        const open=i=>env.SAVES.get(id(i+1,parts[i]),"stream").catch(()=>null);
        for(let i=0;i<Math.min(3,parts.length);i++) pending.push(open(i));
        for(let i=0;i<parts.length;i++){
          const part=await pending.shift();
          if(!part) throw new Error("Pending replication");
          await part.pipeTo(sink,{preventClose:true});
          if(i+3<parts.length) pending.push(open(i+3));
        }
        await sink.close();
      };
      ctx.waitUntil(pump().catch(()=>stream.writable.abort()));
      return new Response(stream.readable,{headers:{"Content-Type":"application/zip","Cache-Control":"private, no-store","Content-Disposition":"attachment; filename=WorldSync.zip"}});
    } catch {return reply(503);}
  }
};
