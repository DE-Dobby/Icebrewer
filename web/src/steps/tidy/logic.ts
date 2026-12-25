// @ts-nocheck
// Tidy columns without the page: SQL and forms, both ways. Ported line by line
// from tidy.html; what the old page knows about types comes in through use().
export type Old = {
  columnKind: (type: string) => string;
  sqlName: (name: string) => string;
  sqlString: (value: unknown) => string;
  condDay: (value: string, type: string) => { sql?: string; problem?: string };
  condNumber: (value: string, type: string) => { sql?: string; problem?: string };
  condSQL: (state: unknown) => { sql?: string; problem?: { code: string; index: number } };
  blankRow: () => Record<string, unknown>;
};
let old: Old;
export const use = (functions: Old) => {
  old = functions;
};

export const tidyTypes=["boolean","int","long","float","double","decimal","date","timestamp","timestamptz","time","string","binary"];
export function tidyIceberg(type){
  const t=String(type);
  const decimal=t.match(/^decimal(?:\d+)?\((\d+),\s*(-?\d+)\)$/);
  if(decimal)return `decimal(${decimal[1]},${decimal[2]})`;
  if(/^u?int(8|16)$|^int32$/.test(t))return "int";
  if(t==="uint32"||t==="int64")return "long";
  if(t==="bool")return "boolean";
  if(t==="float"||t==="double")return t;
  if(t.startsWith("date"))return "date";
  if(t.startsWith("time32")||t.startsWith("time64"))return "time";
  if(t.startsWith("timestamp["))return t.includes("tz=")?"timestamptz":"timestamp";
  if(["text","bool"].includes(old.columnKind(t)))return "string";
  if(/binary/.test(t))return "binary";
  return t;
}

// SQL is compared token by token, so spacing, keyword case and quoting of
// lowercase names do not decide whether a form can show it.
const tidyReserved=new Set(["true","false","null","case","when","then","else","end","and","or","not","date","cast","as"]);
export function tidyTokens(sql){
  const found=[], pattern=/\s+|--|\/\*|'(?:[^']|'')*'|"(?:[^"]|"")*"|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[\p{L}_][\p{L}\p{N}_]*|\$[a-z]+|#[a-z]+|@[a-z]+|<>|<=|>=|!=|\S/gu;
  for(const match of sql.matchAll(pattern)){
    const text=match[0];
    if(/^\s/.test(text))continue;
    if(text==="--"||text==="/*")return null;
    const at=match.index, end=at+text.length;
    if(text[0]==="'")found.push({k:"str",v:text.slice(1,-1).replaceAll("''","'"),at,end});
    else if(text[0]==='"')found.push({k:"quoted",v:text.slice(1,-1).replaceAll('""','"'),at,end});
    else if(/^\d/.test(text))found.push({k:"num",v:text,at,end});
    else if(/^[\p{L}_]/u.test(text))found.push({k:"word",v:text.toLowerCase(),at,end});
    else found.push({k:"mark",v:text,at,end});
  }
  return found;
}
export const tidyName=token=>token&&(token.k==="quoted"||token.k==="word"&&!tidyReserved.has(token.v))?token.v:null;
export function tidySame(written,made){
  const a=tidyTokens(written), b=tidyTokens(made);
  return !!a&&!!b&&a.length===b.length&&b.every((token,i)=>
    token.k==="quoted" ? tidyName(a[i])===token.v : a[i].k===token.k&&a[i].v===token.v);
}
// "$x" stands for a column name, "@x" for a text and "#x" for a number.
export function tidyMatch(tokens,pattern){
  const want=pattern.match(/'(?:[^']|'')*'|[$#@][a-z]+|[\p{L}_]+|\S/gu), found={};
  if(want.length!==tokens.length)return null;
  for(const [i,part] of want.entries()){
    const token=tokens[i], key=part.slice(1);
    if(part[0]==="$"){if(tidyName(token)===null)return null;found[key]=tidyName(token)}
    else if(part[0]==="@"){if(token.k!=="str")return null;found[key]=token.v}
    else if(part[0]==="#"){if(token.k!=="num")return null;found[key]=token.v}
    else if(part[0]==="'"){if(token.k!=="str"||token.v!==part.slice(1,-1))return null}
    else if(token.v!==part.toLowerCase())return null;
  }
  return found;
}

const tidyParts={
  year:"date_part('year', $col)", month:"date_part('month', $col)", day:"date_part('day', $col)",
  yearMonth:"CAST(date_trunc('month', $col) AS DATE)", date:"CAST($col AS DATE)"};
const tidyNumberPattern=/^-?\d+(\.\d+)?$/;
const tidyTypeOf=(columns,name)=>columns.find(c=>c.name===name)?.type;
const tidyWhole=(columns,name)=>old.columnKind(tidyTypeOf(columns,name))==="int";
// Small integers would wrap around silently when their result grows.
const tidyNarrow=type=>/^(u?int(8|16)|int32)$/.test(type);
function tidyLiteral(value,type){
  const kind=old.columnKind(type);
  if(kind==="text")return value===""?{problem:"value"}:{sql:old.sqlString(value)};
  if(kind==="bool")return ["true","false"].includes(value)?{sql:value.toUpperCase()}:{problem:"value"};
  if(kind==="date"||kind==="time")return old.condDay(value,type);
  if(kind==="other")return {problem:"value"};
  return old.condNumber(value,type);
}
function tidyResult(value,columns){
  const {k,v=""}=value||{};
  if(k==="empty")return {sql:"NULL"};
  if(k==="col")return columns.some(c=>c.name===v)?{sql:old.sqlName(v)}:{problem:"column"};
  if(k==="number")return tidyNumberPattern.test(v.trim())?{sql:v.trim()}:{problem:"number"};
  if(k==="bool")return ["true","false"].includes(v)?{sql:v.toUpperCase()}:{problem:"value"};
  return {sql:old.sqlString(v)};
}
// A form to SQL, or the first thing that is missing.
// A plain number would widen these columns, and the result would no longer
// fit the table the column came from.
const tidyCasts={int8:"TINYINT",int16:"SMALLINT",int32:"INT",uint8:"TINYINT UNSIGNED",
  uint16:"SMALLINT UNSIGNED",uint32:"INT UNSIGNED",uint64:"BIGINT UNSIGNED",float:"REAL"};
function tidyKeepType(sql,type){
  if(sql.startsWith("CAST("))return sql;
  const decimal=String(type).match(/^decimal\d*\((\d+), (\d+)\)$/);
  if(decimal)return `CAST(${old.sqlString(sql)} AS DECIMAL(${decimal[1]},${decimal[2]}))`;
  return tidyCasts[type]?`CAST(${sql} AS ${tidyCasts[type]})`:sql;
}
// "plain" leaves the number bare, as earlier versions wrote it.
export function tidyFormSQL(form,columns,plain){
  const has=name=>columns.some(c=>c.name===name);
  if(form.kind==="sql")return form.sql?.trim()?{sql:form.sql.trim()}:{problem:"sql"};
  if(form.kind==="date"){
    return has(form.col)?{sql:tidyParts[form.part].replace("$col",()=>old.sqlName(form.col))}:{problem:"column"};
  }
  if(form.kind==="math"){
    if(!has(form.a)||form.bk==="col"&&!has(form.b))return {problem:"column"};
    const text=String(form.b??"").trim();
    if(form.bk==="num"&&!tidyNumberPattern.test(text))return {problem:"number"};
    let left=old.sqlName(form.a), right=form.bk==="col"?old.sqlName(form.b):text.startsWith("-")?`(${text})`:text;
    // A plain fraction would turn an exact decimal into a float.
    if(form.bk==="num"&&text.includes(".")&&old.columnKind(tidyTypeOf(columns,form.a))==="decimal"){
      const digits=text.replace(/\D/g,"").length, scale=text.split(".")[1].length;
      if(digits>38)return {problem:"range"};
      right=`CAST(${old.sqlString(text)} AS DECIMAL(${digits}, ${scale}))`;
    }
    if(form.op!=="/"&&tidyNarrow(tidyTypeOf(columns,form.a))&&
      (form.bk==="col"?tidyNarrow(tidyTypeOf(columns,form.b)):!text.includes(".")))left=`CAST(${left} AS BIGINT)`;
    if(form.op==="/"){
      // Whole numbers would be cut to a whole result.
      const whole=tidyWhole(columns,form.a)&&(form.bk==="col"?tidyWhole(columns,form.b):!text.includes("."));
      if(whole)left=`CAST(${left} AS DOUBLE)`;
      if(form.bk==="col")right=`nullif(${right}, 0)`;
      else if(Number(text)===0)return {problem:"zero"};
    }
    return {sql:`${left} ${form.op} ${right}`};
  }
  if(form.kind==="part"){
    if(!has(form.col))return {problem:"column"};
    const whole=value=>/^\d+$/.test(String(value??"").trim());
    if(form.mode==="split"){
      if(!form.sep)return {problem:"separator"};
      return whole(form.index)&&+form.index>0?{sql:`split_part(${old.sqlName(form.col)}, ${old.sqlString(form.sep)}, ${+form.index})`}:{problem:"position"};
    }
    if(!whole(form.start)||+form.start<1)return {problem:"position"};
    const length=String(form.length??"").trim();
    if(length&&!whole(length))return {problem:"position"};
    return {sql:`substr(${old.sqlName(form.col)}, ${+form.start}${length?`, ${+length}`:""})`};
  }
  if(form.kind==="concat"){
    const names=form.cols||[];
    if(names.length<2||!names.every(has))return {problem:"two"};
    const list=names.map(old.sqlName).join(", ");
    return {sql:form.sep?`concat_ws(${old.sqlString(form.sep)}, ${list})`:`concat(${list})`};
  }
  if(form.kind==="fill"){
    if(!has(form.col))return {problem:"column"};
    const type=tidyTypeOf(columns,form.col);
    let other;
    if(form.with==="col"){
      if(!has(form.other))return {problem:"column"};
      other=old.sqlName(form.other);
    }else{
      const literal=tidyLiteral(String(form.value??""),type);
      if(!literal.sql)return literal;
      other=plain?literal.sql:tidyKeepType(literal.sql,type);
    }
    // Empty text counts as empty, as in the Filter step.
    const source=old.columnKind(type)==="text"?`nullif(${old.sqlName(form.col)}, '')`:old.sqlName(form.col);
    return {sql:`coalesce(${source}, ${other})`};
  }
  const rows=(form.rows||[]).map(row=>({...row,type:tidyTypeOf(columns,row.col)??row.type}));
  if(rows.some(row=>row.col&&!has(row.col)))return {problem:"column"};
  const condition=old.condSQL({match:form.match,rows});
  if(condition.problem)return {problem:condition.problem.code,row:condition.problem.index};
  const then=tidyResult(form.then,columns), other=tidyResult(form.else,columns);
  if(!then.sql)return then;
  if(!other.sql)return other;
  return {sql:`CASE WHEN ${condition.sql} THEN ${then.sql}${other.sql==="NULL"?"":` ELSE ${other.sql}`} END`};
}

export const tidyBlankResult=k=>({k,v:""});
export function tidyBlankForm(kind="date"){
  return {at:null,name:"",type:"",kind,col:"",part:"yearMonth",a:"",op:"+",bk:"col",b:"",mode:"chars",
    start:"1",length:"",sep:"",index:"1",cols:["",""],with:"value",value:"",other:"",
    match:"all",rows:[old.blankRow()],then:tidyBlankResult("text"),else:tidyBlankResult("empty"),sql:""};
}
// The operand of coalesce() or of THEN and ELSE, back into form values.
export function tidyOperand(tokens){
  const [first]=tokens;
  if(tokens.length===1){
    if(first.k==="str")return {k:"text",v:first.v};
    if(first.k==="num")return {k:"number",v:first.v};
    if(first.k==="word"&&(first.v==="true"||first.v==="false"))return {k:"bool",v:first.v};
    if(first.k==="word"&&first.v==="null")return {k:"empty",v:""};
    if(tidyName(first)!==null)return {k:"col",v:tidyName(first)};
  }
  if(tokens.length===2&&first.v==="-"&&tokens[1].k==="num")return {k:"number",v:"-"+tokens[1].v};
  if(first.v==="cast"&&tokens[1]?.v==="("){
    const minus=tokens[2]?.v==="-", number=tokens[minus?3:2];
    if(number?.k==="num")return {k:"number",v:(minus?"-":"")+number.v};
  }
  const text=tokens.find(t=>t.k==="str");
  if(text&&(first.v==="cast"||first.v==="date"))return {k:"cast",v:text.v.replace(/ 00:00:00$/,"")};
  return null;
}
// SQL to a form, only when the form writes the same thing. A CASE also needs
// the server to read its condition, so its text is returned for that.
export function tidyParse(sql,columns){
  const tokens=tidyTokens(sql);
  if(!tokens?.length)return null;
  const has=name=>columns.some(c=>c.name===name);
  const made=form=>{
    const result=tidyFormSQL(form,columns);
    if(result.sql&&tidySame(sql,result.sql))return form;
    const bare=form.kind==="fill"&&tidyFormSQL(form,columns,true).sql;
    return bare&&tidySame(sql,bare)?form:null;
  };
  const tried=(pattern,values)=>{
    const found=tidyMatch(tokens,pattern);
    return found&&made({...tidyBlankForm(),...values(found)});
  };
  for(const [part,pattern] of Object.entries(tidyParts)){
    const form=tried(pattern,f=>({kind:"date",part,col:f.col}));
    if(form)return form;
  }
  for(const op of ["+","-","*","/"]){
    for(const left of ["$a",`CAST($a AS ${op==="/"?"DOUBLE":"BIGINT"})`]){
      const numbers=[["#b","num"],["(-#b)","neg"],["CAST(@b AS DECIMAL(#p, #s))","num"]];
      for(const [right,bk] of [op==="/"?["nullif($b, 0)","col"]:["$b","col"],...numbers]){
        const form=tried(`${left} ${op} ${right}`,f=>({kind:"math",op,a:f.a,bk:bk==="col"?"col":"num",b:bk==="neg"?"-"+f.b:f.b}));
        if(form)return form;
      }
    }
  }
  for(const [pattern,values] of [
    ["substr($col, #start)",f=>({mode:"chars",...f})],
    ["substr($col, #start, #length)",f=>({mode:"chars",...f})],
    ["split_part($col, @sep, #index)",f=>({mode:"split",...f})]]){
    const form=tried(pattern,f=>({kind:"part",...values(f)}));
    if(form)return form;
  }
  const head=tokens[0].v;
  if(["concat","concat_ws"].includes(head)&&tokens[1]?.v==="("&&tokens.at(-1).v===")"){
    const items=tokens.slice(2,-1).filter(t=>t.v!==","||t.k!=="mark");
    const sep=head==="concat_ws"?items.shift():null;
    if(sep===undefined||sep&&sep.k!=="str")return null;
    return made({...tidyBlankForm("concat"),sep:sep?.v||"",cols:items.map(tidyName)});
  }
  if(head==="coalesce"&&tokens[1]?.v==="("&&tokens.at(-1).v===")"){
    let body=tokens.slice(2,-1), col, rest;
    if(body[0]?.v==="nullif"){
      col=tidyName(body[2]??{});
      rest=body.slice(7);
    }else{
      col=tidyName(body[0]??{});
      rest=body.slice(2);
    }
    const value=rest.length&&has(col)&&tidyOperand(rest);
    if(!value)return null;
    return made({...tidyBlankForm("fill"),col,with:value.k==="col"?"col":"value",
      other:value.k==="col"?value.v:"",value:value.k==="col"?"":value.v});
  }
  if(head==="case"&&tokens[1]?.v==="when"&&tokens.at(-1).v==="end"){
    const marks={};
    let depth=0;
    for(const [i,t] of tokens.entries()){
      if(t.v==="("&&t.k==="mark")depth++;
      else if(t.v===")"&&t.k==="mark")depth--;
      else if(!depth&&t.k==="word"&&["when","then","else"].includes(t.v)){
        if(marks[t.v]!==undefined)return null;
        marks[t.v]=i;
      }else if(!depth&&t.k==="word"&&t.v==="case"&&i)return null;
    }
    if(marks.then===undefined||marks.then<3)return null;
    const then=tokens.slice(marks.then+1,marks.else??tokens.length-1);
    const other=marks.else===undefined?null:tokens.slice(marks.else+1,-1);
    const a=then.length&&tidyOperand(then), b=other?other.length&&tidyOperand(other):tidyBlankResult("empty");
    if(!a||!b||a.k==="cast"||b.k==="cast")return null;
    return {condition:sql.slice(tokens[2].at,tokens[marks.then-1].end),then:a,else:b};
  }
  return null;
}

export const changed = (e) => !!e && (e.drop || e.name !== e.from || !!e.type);

/** How often each name of the result is used, lowercased. */
export function names(build, columns) {
  const used = new Map();
  const add = (name) => used.set(name.toLowerCase(), (used.get(name.toLowerCase()) || 0) + 1);
  const edits = new Map(build.edits.map((e) => [e.from, e]));
  for (const c of columns || []) if (!edits.has(c.name)) add(c.name);
  for (const e of build.edits) if (!e.drop) add(e.name);
  for (const c of build.add) add(c.name);
  return used;
}
export const decimal = (type) => {
  const found = String(type).match(/^decimal\(([^,]*),([^,]*)\)$/);
  return found && [found[1], found[2]];
};
export const decimalOk = (type) => {
  const [p, s] = decimal(type) || [];
  return /^\d+$/.test(p) && /^\d+$/.test(s) && +p >= 1 && +p <= 38 && +s <= +p;
};
/** A size stays as typed, so that 1.5 is refused rather than taken as 15. */
export const typed = (text) => text.replace(/,/g, ".");

/** What is wrong with one row, as a code and the field to fix. */
export function rowProblem(edit, used, columns) {
  if (!edit) return;
  if (columns && !columns.some((c) => c.name === edit.from)) return { code: "gone", focus: "keep" };
  if (edit.drop) return;
  if (!edit.name.trim()) return { code: "name", focus: "name" };
  if (used.get(edit.name.toLowerCase()) > 1) return { code: "duplicate", focus: "name" };
  if (edit.type.startsWith("decimal") && !decimalOk(edit.type)) return { code: "decimal", focus: "precision" };
}

export function counts(build) {
  const kept = build.edits.filter((e) => !e.drop);
  return {
    renamed: kept.filter((e) => e.name !== e.from).length,
    retyped: kept.filter((e) => e.type).length,
    left: build.edits.length - kept.length,
    added: build.add.length,
  };
}

/** The SQL a form stands for. An untouched form keeps the text it opened. */
export function formResult(form, columns) {
  const made = tidyFormSQL(form, columns);
  return made.sql && form.opened && tidySame(form.opened, made.sql) ? { sql: form.opened } : made;
}

export function formProblem(build, columns) {
  const form = build.form;
  const name = form.name.trim();
  if (!name) return "name";
  const used = names(build, columns);
  const own = form.at !== null && build.add[form.at].name.toLowerCase() === name.toLowerCase() ? 1 : 0;
  if ((used.get(name.toLowerCase()) || 0) > own) return "duplicate";
}
