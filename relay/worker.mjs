const publicHex = "b25df878c1af89c30dba7bace595774e005707b373b62d202e7dab5de10daa61";
const decode = s => Uint8Array.from(atob(s.replaceAll("-", "+").replaceAll("_", "/")), c=>c.charCodeAt(0));
const reply = status => new Response(null,{status,headers:{"Cache-Control":"no-store"}});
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
        if(Number(req.headers.get("content-length"))!==size) return reply(400);
        const bytes = await req.arrayBuffer();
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
        const missing=parts.flatMap((tag,i)=>tag&&!names.has(id(i+1,tag))?[i+1]:[]);
        return missing.length ? new Response(null,{status:404,headers:{"X-Missing":missing.join(",")}}):reply(200);
      }
      const stream=new FixedLengthStream(size);
      const pump=async()=>{
        // Open the next streams while forwarding this one, retaining byte order.
        const pending=[];
        const open=i=>env.SAVES.get(id(i+1,parts[i]),"stream").catch(()=>null);
        for(let i=0;i<Math.min(3,parts.length);i++) pending.push(open(i));
        for(let i=0;i<parts.length;i++){
          const part=await pending.shift();
          if(!part) throw new Error("Pending replication");
          await part.pipeTo(stream.writable,{preventClose:true});
          if(i+3<parts.length) pending.push(open(i+3));
        }
        await stream.writable.close();
      };
      ctx.waitUntil(pump().catch(()=>stream.writable.abort()));
      return new Response(stream.readable,{headers:{"Content-Type":"application/zip","Cache-Control":"private, no-store","Content-Disposition":"attachment; filename=WorldSync.zip"}});
    } catch {return reply(503);}
  }
};
