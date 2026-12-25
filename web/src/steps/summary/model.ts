// @ts-nocheck
// Aggregate and Remove duplicates without the page: settings and rows, both ways.
// Ported line by line from summary.html; what the old page knows about types
// comes in through use().
export type Old = {
  columnKind: (type: string) => string;
  sqlName: (name: string) => string;
  sqlBare: (name: string) => boolean;
  sqlWords: Set<string>;
};
let old: Old;
export const use = (functions: Old) => {
  old = functions;
};

export const sumFns=["sum","avg","count","distinct","min","max"];
export const sumNumbers=["int","float","decimal"];
export const sumFits=(fn,kind)=>fn==="sum"||fn==="avg" ? sumNumbers.includes(kind)
  : fn==="min"||fn==="max"||fn==="distinct" ? kind!=="other" : false;
export const sumUnits=["day","week","month","year"];
export const sumPlain=name=>/^[A-Za-z_]\w*$/.test(name);
export const sumRef=name=>old.sqlBare(name)?name:old.sqlName(name);
export function sumColumn(text,columns){
  const quoted=/^"((?:[^"]|"")*)"$/.exec(text);
  const name=quoted?quoted[1].replaceAll('""','"'):/^[A-Za-z_]\w*$/.test(text)?text.toLowerCase():null;
  return name===null?undefined:columns.find(c=>c.name===name);
}
export const sumRefPattern='("(?:[^"]|"")*"|[A-Za-z_]\\w*)';
export const sumCalcPattern=new RegExp(`^(sum|avg|min|max)\\(\\s*${sumRefPattern}\\s*\\)$`,"i");
export const sumDistinctPattern=new RegExp(`^count\\(\\s*distinct\\s+${sumRefPattern}\\s*\\)$`,"i");
export const sumTruncPattern=new RegExp(`^date_trunc\\(\\s*'(day|week|month|year)'\\s*,\\s*${sumRefPattern}\\s*\\)$`,"i");
export const sumDayPattern=new RegExp(`^cast\\(\\s*date_trunc\\(\\s*'(week|month|year)'\\s*,\\s*${sumRefPattern}\\s*\\)\\s+as\\s+date\\s*\\)$`,"i");
// A column name alone, which the input no longer has. It stays a column of the
// lists, shown as missing, and is not taken for a formula.
export function sumGone(text){
  const quoted=/^"((?:[^"]|"")*)"$/.exec(text);
  if(quoted)return quoted[1].replaceAll('""','"');
  return /^[A-Za-z_]\w*$/.test(text)&&!old.sqlWords.has(text.toLowerCase())?text.toLowerCase():undefined;
}
export const sumLacks=(columns,name)=>!!columns&&!!name&&!columns.some(c=>c.name===name);
export function sumReadCalc(name,expr,columns){
  const was=key=>({key,expr});
  if(/^count\(\s*\*\s*\)$/i.test(expr))return {fn:"count",col:"",type:"",name,was:was("count:")};
  let match=sumDistinctPattern.exec(expr), fn="distinct", ref=match?.[1];
  if(!match){match=sumCalcPattern.exec(expr);fn=match?.[1].toLowerCase();ref=match?.[2]}
  const column=match&&sumColumn(ref,columns);
  if(column&&sumFits(fn,old.columnKind(column.type)))
    return {fn,col:column.name,type:column.type,name,was:was(fn+":"+column.name)};
  const gone=match&&!column?sumGone(ref):undefined;
  if(gone!==undefined)return {fn,col:gone,type:"",name,was:was(fn+":"+gone)};
  return {sql:true,expr,name};
}
export function sumReadGroup(name,expr,columns){
  const made=(column,unit)=>({col:column.name,type:column.type,unit,name,was:{key:unit+":"+column.name,expr}});
  let column=sumColumn(expr,columns);
  if(column)return made(column,"");
  const plain=sumTruncPattern.exec(expr), day=sumDayPattern.exec(expr), match=plain||day;
  column=match&&sumColumn(match[2],columns);
  // date_trunc turns a date into a time, so a date is only exact when cast back.
  if(column&&old.columnKind(column.type)===(plain?"time":"date"))return made(column,match[1].toLowerCase());
  const gone=sumGone(expr);
  if(gone!==undefined)return made({name:gone,type:""},"");
  return {sql:true,expr,name};
}
export function sumSplit(text){
  const parts=[];
  let start=0, quote="";
  for(let i=0;i<text.length;i++){
    const c=text[i];
    if(quote){if(c===quote)quote=""}
    else if(c==='"'||c==="'")quote=c;
    else if(c==="("||c===")")return null;
    else if(c===","){parts.push(text.slice(start,i).trim());start=i+1}
  }
  parts.push(text.slice(start).trim());
  return parts;
}
// The settings as rows, or null when the rows cannot say the text exactly.
export function sumRead(n,columns){
  const state:any={mapped:!!n.groupMap,groups:[],calcs:[]};
  if(n.groupMap)state.groups=n.groupMap.map(([name,expr])=>sumReadGroup(name,expr,columns));
  else if(n.c[0][1].trim()){
    const parts=sumSplit(n.c[0][1]), found=parts?.map(p=>
      sumColumn(p,columns)||(sumGone(p)!==undefined?{name:sumGone(p),type:""}:undefined));
    if(found&&found.every(Boolean))state.groups=found.map(c=>({col:c.name,type:c.type,unit:"",name:c.name}));
    else state.text=n.c[0][1];
  }
  let metrics=n.metricMap;
  if(!metrics){
    metrics=[];
    for(const line of n.c[1][1].split("\n")){
      if(!line.trim())continue;
      if(line.startsWith("  ")&&metrics.length){metrics.at(-1)[1]+="\n"+line.slice(2);continue}
      const at=line.indexOf(":");
      if(at<1)return null;
      metrics.push([line.slice(0,at).trim(),line.slice(at+1).replace(/^ /,"")]);
    }
  }
  state.calcs=metrics.map(([name,expr])=>sumReadCalc(name,expr,columns));
  return state;
}
export const sumGroupKey=g=>g.unit+":"+g.col;
export function sumGroupExpr(g){
  if(g.sql)return g.expr;
  if(g.was?.key===sumGroupKey(g))return g.was.expr;
  if(!g.unit)return sumRef(g.col);
  const cut=`date_trunc('${g.unit}', ${sumRef(g.col)})`;
  return old.columnKind(g.type)==="date"?`CAST(${cut} AS DATE)`:cut;
}
export function sumCalcExpr(c){
  if(c.sql)return c.expr;
  if(c.was?.key===c.fn+":"+c.col)return c.was.expr;
  if(c.fn==="count")return "count(*)";
  return c.fn==="distinct"?`count(DISTINCT ${sumRef(c.col)})`:`${c.fn}(${sumRef(c.col)})`;
}
export function sumRowProblem(row,group){
  if(row.sql){if(!row.expr.trim())return "expression"}
  else if(group||row.fn!=="count"){if(!row.col)return "column"}
  return row.name.trim()?null:"name";
}
// The first thing that keeps a row out of the settings, groups first.
export function sumProblem(state,columns){
  const names=new Set();
  const rows=[...state.groups.map((row,i)=>["g",row,i]),...state.calcs.map((row,i)=>["c",row,i])];
  for(const [part,row,index] of rows){
    let code=sumRowProblem(row,part==="g");
    if(!code&&columns&&!row.sql&&row.col){
      const column=columns.find(c=>c.name===row.col);
      if(!column)code="missing";
      else if(part==="c"&&!sumFits(row.fn,old.columnKind(column.type)))code="type";
    }
    if(!code&&names.has(row.name))code="twice";
    if(code)return {part,index,code,row};
    names.add(row.name);
  }
  if(!state.calcs.length)return {part:"add",index:0,code:"none",row:{}};
}
// What the rows write. Unfinished rows are left out.
export function sumSettings(state){
  const groups=state.groups.filter(g=>!sumRowProblem(g,true));
  const calcs=state.calcs.filter(c=>!sumRowProblem(c));
  const mapped=state.mapped||groups.some(g=>g.sql||g.unit||g.name!==g.col);
  const groupMap=mapped&&groups.length?groups.map(g=>[g.name,sumGroupExpr(g)]):undefined;
  const group=groupMap?groups.map(g=>g.name).join(", ")
    :state.text??groups.map(g=>sumRef(g.col)).join(", ");
  const pairs=calcs.map(c=>[c.name,sumCalcExpr(c)]);
  const metricMap=pairs.every(([name])=>sumPlain(name))?undefined:pairs;
  const metrics=pairs.map(([name,expr])=>name+": "+expr.replaceAll("\n","\n  ")).join("\n");
  return {group,groupMap,metrics,metricMap};
}
export function sumFreeName(state,row,base){
  const taken=new Set([...state.groups,...state.calcs].filter(r=>r!==row).map(r=>r.name));
  let name=base;
  for(let i=2;taken.has(name);i++)name=`${base}_${i}`;
  return name;
}
// Proposed names follow the choice until the user types one.
export function sumPropose(state:any,row:any,group?:boolean){
  if(!row.auto||!group&&row.fn!=="count"&&!row.col)return;
  const base=group?(row.unit?row.col+"_"+row.unit:row.col)
    :row.fn==="count"?"row_count":{sum:"total",avg:"avg",distinct:"distinct",min:"min",max:"max"}[row.fn]+"_"+row.col;
  row.name=sumFreeName(state,row,base);
}
