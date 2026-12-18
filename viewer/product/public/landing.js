(() => {
  const input = document.getElementById("geojson-file");
  const drop = document.getElementById("drop-zone");
  const message = document.getElementById("inspector-message");
  const results = document.getElementById("inspection-results");
  const MAX_BYTES = 5 * 1024 * 1024;
  const NS = "http://www.w3.org/2000/svg";
  const fmt = (n, d = 5) => Number(n).toLocaleString(undefined, {maximumFractionDigits:d});
  const haversine = (a,b) => {
    const rad = Math.PI/180, lat1=a[1]*rad, lat2=b[1]*rad;
    const dLat=(b[1]-a[1])*rad, dLon=(b[0]-a[0])*rad;
    const h=Math.sin(dLat/2)**2+Math.cos(lat1)*Math.cos(lat2)*Math.sin(dLon/2)**2;
    return 6371008.8*2*Math.atan2(Math.sqrt(h),Math.sqrt(1-h));
  };
  const linesOf = geometry => geometry?.type==="LineString" ? [geometry.coordinates] : geometry?.type==="MultiLineString" ? geometry.coordinates : [];
  const inspectLine = coordinates => {
    if(!Array.isArray(coordinates)||coordinates.length<2) throw new Error("A line needs at least two coordinate positions.");
    let length=0, vertices=0;
    for(const part of coordinates){
      if(!Array.isArray(part)||part.length<2) throw new Error("A line part needs at least two positions.");
      vertices+=part.length;
      for(let i=0;i<part.length;i++){
        const p=part[i];
        if(!Array.isArray(p)||p.length<2||typeof p[0]!=="number"||!Number.isFinite(p[0])||typeof p[1]!=="number"||!Number.isFinite(p[1])) throw new Error("Coordinates must contain finite longitude and latitude values.");
        const lon=p[0],lat=p[1];
        if(lon < -180 || lon > 180 || lat < -90 || lat > 90) throw new Error("A coordinate falls outside WGS84 longitude/latitude bounds.");
        if(i) length+=haversine(part[i-1],p);
      }
    }
    return {vertices,length};
  };
  function setMessage(text,isError=false){message.textContent=text;message.classList.toggle("error",isError);}
  function metric(label,value){const el=document.createElement("div");el.className="result-metric";const l=document.createElement("span"),v=document.createElement("strong");l.textContent=label;v.textContent=value;el.append(l,v);return el;}
  function svgEl(tag,attrs={}){const el=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))el.setAttribute(k,String(v));return el;}
  function drawGeometry(features,bounds){
    const svg=document.getElementById("geometry-svg");svg.replaceChildren();
    for(let i=0;i<5;i++){const y=35+i*72;svg.append(svgEl("path",{d:"M 0 "+y+" H 600",stroke:"#e2e1d9","stroke-width":"1",fill:"none"}));}
    const [minX,minY,maxX,maxY]=bounds,dx=Math.max(maxX-minX,1e-8),dy=Math.max(maxY-minY,1e-8);
    const scale=Math.min(550/dx,310/dy),w=dx*scale,h=dy*scale,ox=(600-w)/2,oy=(360-h)/2;
    for(const feature of features){
      for(const part of linesOf(feature.geometry)){
        const points=part.map(([x,y])=>[ox+(x-minX)*scale,360-(oy+(y-minY)*scale)]);
        const d=points.map((p,i)=>(i?"L":"M")+p[0].toFixed(2)+" "+p[1].toFixed(2)).join(" ");
        svg.append(svgEl("path",{d,fill:"none",stroke:"#ff542d","stroke-width":"2.5","stroke-linecap":"round","stroke-linejoin":"round"}));
        svg.append(svgEl("circle",{cx:points[0][0],cy:points[0][1],r:"3.5",fill:"#090a09",stroke:"#ff542d","stroke-width":"1.5"}));
        const end=points[points.length-1];svg.append(svgEl("circle",{cx:end[0],cy:end[1],r:"3.5",fill:"#ff542d"}));
      }
    }
  }
  function renderReport(fileName,features,rows,bounds,ignored){
    document.getElementById("result-name").textContent=fileName;
    const metrics=document.getElementById("result-metrics");metrics.replaceChildren(
      metric("FEATURES",String(features.length)),
      metric("LINE FEATURES",String(rows.length)),
      metric("VERTICES",fmt(rows.reduce((n,r)=>n+r.vertices,0),0)),
      metric("LINE LENGTH",fmt(rows.reduce((n,r)=>n+r.length,0)/1000,2)+" km")
    );
    const b=document.getElementById("bounds-panel");b.replaceChildren();
    const label=document.createElement("div");label.className="mini-label";label.textContent="SPATIAL EXTENT / WGS84";b.append(label);
    [["WEST",bounds[0]],["SOUTH",bounds[1]],["EAST",bounds[2]],["NORTH",bounds[3]]].forEach(([name,value])=>{const row=document.createElement("div");row.className="bound-row";const s=document.createElement("span"),v=document.createElement("strong");s.textContent=name;v.textContent=fmt(value,7);row.append(s,v);b.append(row);});
    const tbody=document.getElementById("feature-rows");tbody.replaceChildren();
    rows.forEach((r,i)=>{const tr=document.createElement("tr");[r.name||("Feature "+(i+1)),r.type,fmt(r.vertices,0),fmt(r.length/1000,3)+" km","WGS84 range OK"].forEach(value=>{const td=document.createElement("td");td.textContent=value;tr.append(td);});tbody.append(tr);});
    if(!rows.length){const tr=document.createElement("tr"),td=document.createElement("td");td.colSpan=5;td.textContent="No line features found. Non-line features were not analysed.";tr.append(td);tbody.append(tr);}
    drawGeometry(features.filter(f=>linesOf(f.geometry).length),bounds);
    results.classList.remove("hidden");
    setMessage("Inspection complete. "+rows.length+" line feature(s) checked; "+ignored+" non-line feature(s) not analysed. Your file stayed in this browser.");
  }
  async function inspect(file){
    results.classList.add("hidden");
    if(!file)return;
    if(file.size<1||file.size>MAX_BYTES){setMessage("Choose a non-empty GeoJSON file no larger than 5 MB.",true);return;}
    try{
      const text=await file.text(),doc=JSON.parse(text);
      const features=doc.type==="FeatureCollection"&&Array.isArray(doc.features)?doc.features:doc.type==="Feature"?[doc]:null;
      if(!features)throw new Error("Expected a GeoJSON FeatureCollection or Feature.");
      if(features.length>10000)throw new Error("The public inspector is limited to 10,000 features per file.");
      const rows=[],all=[],lineFeatures=[];let ignored=0;
      features.forEach((feature,index)=>{
        if(!feature||feature.type!=="Feature"||!feature.geometry){ignored++;return;}
        const parts=linesOf(feature.geometry);
        if(!parts.length){ignored++;return;}
        const result=inspectLine(parts);
        for(const part of parts)for(const p of part)all.push([Number(p[0]),Number(p[1])]);
        const props=feature.properties||{};
        rows.push({name:String(props.route_name||props.name||props.ref||feature.id||("Feature "+(index+1))),type:feature.geometry.type,vertices:result.vertices,length:result.length});
        lineFeatures.push(feature);
      });
      if(!all.length)throw new Error("No valid LineString or MultiLineString geometry was found.");
      const bounds=[Infinity,Infinity,-Infinity,-Infinity];for(const p of all){bounds[0]=Math.min(bounds[0],p[0]);bounds[1]=Math.min(bounds[1],p[1]);bounds[2]=Math.max(bounds[2],p[0]);bounds[3]=Math.max(bounds[3],p[1]);}
      renderReport(file.name,features,rows,bounds,ignored);
    }catch(error){setMessage(error.message||"The file could not be inspected.",true);}
  }
  input.addEventListener("change",()=>inspect(input.files?.[0]));
  ["dragenter","dragover"].forEach(type=>drop.addEventListener(type,e=>{e.preventDefault();drop.classList.add("dragging");}));
  ["dragleave","drop"].forEach(type=>drop.addEventListener(type,e=>{e.preventDefault();drop.classList.remove("dragging");}));
  drop.addEventListener("drop",e=>{const file=e.dataTransfer?.files?.[0];if(file)inspect(file);});
  document.getElementById("reset-inspection").addEventListener("click",()=>{input.value="";results.classList.add("hidden");setMessage("Accepts a GeoJSON FeatureCollection or Feature. LineString and MultiLineString features are inspected.");});
})();