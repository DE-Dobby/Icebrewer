// Condition rows to SQL, ported from conditions.html. conditions.py reads the
// same forms back. A row's type is the input column's; rel ("day", "last" or
// "month") counts from the job's run date instead of a chosen day.
import { columnKind, sqlName, sqlString } from "../../core/values.ts";

export type Row = {
  col: string; type: string; op: string; a: string; b: string;
  list?: string[]; empty?: boolean; rel?: string; days?: string;
};
export type State = { match: string; rows: Row[]; from?: { sql: string; state: State } };
type Result = { sql?: string; problem?: string };

export const blankRow = (): Row => ({ col: "", type: "", op: "", a: "", b: "" });
export const condCopy = (state: State): State => JSON.parse(JSON.stringify(state));
export const condComparable = (state: State) => JSON.stringify([state.match, state.rows.map((r) =>
  [r.col, r.op, r.a || "", r.b || "", r.list || [], !!r.empty, r.rel || "", r.rel === "last" ? String(r.days) : ""])]);

export const condOps: Record<string, string[]> = {
  int:["eq","ne","gt","ge","lt","le","between"], float:["eq","ne","gt","ge","lt","le","between"],
  decimal:["eq","ne","gt","ge","lt","le","between"], date:["on","onafter","onbefore","after","before","between"],
  time:["on","onafter","onbefore","after","before","between"], text:["is","isnot","contains","starts","ends","oneof","noneof"],
  bool:["true","false"], other:[]};
for(const ops of Object.values(condOps))ops.push("empty","notempty");
const condNextDay = (day: string) => new Date(Date.parse(day + "T00:00:00Z") + 86400000).toISOString().slice(0, 10);
export function condNumber(value: unknown, type: string): Result {
  // Commas are dropped only where they group thousands: 1,000 but not 1,5 or 0,001.
  // Written as 0.5 and 5, the way SQL is read back.
  let typed=String(value??"").trim();
  if(/^[+-]?[1-9]\d{0,2}(,\d{3})+(\.\d*)?$/.test(typed))typed=typed.replaceAll(",","");
  const v=typed.replace(/^\+/,"").replace(/^(-?)\./,"$10.").replace(/\.(?=$|[eE])/,""), kind=columnKind(type);
  if(!v)return {problem:"value"};
  if(kind==="int"){
    if(!/^-?\d+$/.test(v))return {problem:"whole"};
    const signed=!type.startsWith("u"), limit=1n<<BigInt(Number(type.split("int")[1])-(signed?1:0));
    return BigInt(v)<(signed?-limit:0n)||BigInt(v)>=limit ? {problem:"range"} : {sql:v};
  }
  if(kind==="float"){
    if(!/^-?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/.test(v))return {problem:"number"};
    const n=Number(v);
    if(!Number.isFinite(n))return {problem:"range"};
    if(type!=="float"||Math.fround(n)===n)return {sql:v};
    return Number.isFinite(Math.fround(n)) ? {sql:`CAST(${sqlString(v)} AS REAL)`} : {problem:"range"};
  }
  if(!/^-?(\d+(\.\d*)?|\.\d+)$/.test(v))return {problem:"number"};
  const [precision,scale]=type.match(/-?\d+/g)!.slice(-2).map(Number);
  const [whole,fraction=""]=v.replace("-","").split(".");
  if(fraction.replace(/0+$/,"").length>Math.max(scale,0)||whole.replace(/^0+/,"").length>precision-scale)
    return {problem:"range"};
  // A plain fraction would be read as an inexact float.
  return {sql:/^-?\d{1,18}$/.test(v)?v:`CAST(${sqlString(v)} AS DECIMAL(${precision}, ${scale}))`};
}
// A date literal, or the midnight that starts that day.
export function condDay(value: unknown, type: string): Result {
  const v=String(value??"");
  if(!v)return {problem:"date"};
  const time=Date.parse(v+"T00:00:00Z");
  if(!/^\d{4}-\d\d-\d\d$/.test(v)||v<"0001-01-01"||Number.isNaN(time)||
    new Date(time).toISOString().slice(0,10)!==v)return {problem:"date"};
  if(columnKind(type)==="date")return {sql:`DATE '${v}'`};
  const unit=type.match(/timestamp\[(\w+)/)![1] as "s" | "ms" | "us" | "ns";
  // Nanoseconds only reach from 1677 to 2262.
  if(unit==="ns"&&(v<"1677-09-22"||v>"2262-04-10"))return {problem:"range"};
  const digits={s:0,ms:3,us:6,ns:9}[unit];
  return {sql:`CAST('${v} 00:00:00' AS TIMESTAMP(${digits}))`};
}
// The midnight that ends that day. Added in SQL, it keeps the chosen day
// readable, tells "after" from "on or after", and works for 9999-12-31.
const condDayEnd = (midnight: string | undefined) => midnight+" + INTERVAL '1 DAY'";
export function condRow(row: Row): Result {
  if(!row.col)return {problem:"column"};
  const kind=columnKind(row.type), op=row.op, col=sqlName(row.col), text=kind==="text";
  if(!condOps[kind].includes(op))return {problem:"operator"};
  if(op==="empty")return {sql:text?`(${col} IS NULL OR ${col} = '')`:`${col} IS NULL`};
  if(op==="notempty")return {sql:text?`${col} <> ''`:`${col} IS NOT NULL`};
  if(op==="true"||op==="false")return {sql:`${col} = ${op.toUpperCase()}`};
  if(op==="oneof"||op==="noneof"){
    const list=(row.list||[]).filter(v=>v!=="").map(sqlString);
    if(!list.length){
      if(!row.empty)return {problem:"pick"};
      return condRow({...row,op:op==="oneof"?"empty":"notempty"});
    }
    if(op==="oneof")return {sql:row.empty
      ? `(${col} IN (${list.join(", ")}) OR ${col} IS NULL OR ${col} = '')`
      : `${col} IN (${list.join(", ")})`};
    // NOT IN drops NULL by itself. Without (empty), NULL rows are kept.
    return {sql:row.empty ? `${col} NOT IN (${[...list,"''"].join(", ")})`
      : `(${col} NOT IN (${list.join(", ")}) OR ${col} IS NULL)`};
  }
  if(text){
    const a=String(row.a??"");
    if(!a)return {problem:"value"};
    const value=sqlString(a);
    if(op==="is")return {sql:`${col} = ${value}`};
    if(op==="isnot")return {sql:`(${col} <> ${value} OR ${col} IS NULL)`};
    return {sql:`${({contains:"contains",starts:"starts_with",ends:"ends_with"} as Record<string,string>)[op]}(${col}, ${value})`};
  }
  if((kind==="date"||kind==="time")&&op==="on"&&row.rel)return condRunDate(col,kind,row);
  if(kind==="date"||kind==="time"){
    const time=kind==="time";
    const a=condDay(row.a,row.type);
    if(!a.sql)return a;
    if(op==="between"){
      const b=condDay(row.b,row.type);
      if(!b.sql)return b;
      if(!time)return {sql:`${col} BETWEEN ${a.sql} AND ${b.sql}`};
    }
    if(!time){
      return {sql:`${col} ${({on:"=",onafter:">=",onbefore:"<=",after:">",before:"<"} as Record<string,string>)[op]} ${a.sql}`};
    }
    if(op==="before")return {sql:`${col} < ${a.sql}`};
    if(op==="onafter")return {sql:`${col} >= ${a.sql}`};
    if(op==="after")return {sql:`${col} >= ${condDayEnd(a.sql)}`};
    if(op==="onbefore")return {sql:`${col} < ${condDayEnd(a.sql)}`};
    // "on" and "between" stop before the next midnight.
    const last=op==="on"?row.a:row.b;
    const end=last==="9999-12-31"?condDayEnd(condDay(last,row.type).sql):condDay(condNextDay(last),row.type).sql||condDayEnd(condDay(last,row.type).sql);
    return {sql:`(${col} >= ${a.sql} AND ${col} < ${end})`};
  }
  const a=condNumber(row.a,row.type);
  if(!a.sql)return a;
  if(op==="between"){
    const b=condNumber(row.b,row.type);
    return b.sql?{sql:`${col} BETWEEN ${a.sql} AND ${b.sql}`}:b;
  }
  if(op==="ne")return {sql:`(${col} <> ${a.sql} OR ${col} IS NULL)`};
  return {sql:`${col} ${({eq:"=",gt:">",ge:">=",lt:"<",le:"<="} as Record<string,string>)[op]} ${a.sql}`};
}
// $run_date is a bound DATE. A timestamp stops before the next midnight.
function condRunDate(col: string, kind: string, row: Row): Result {
  let from="$run_date";
  if(row.rel==="month")from="CAST(date_trunc('month', $run_date) AS DATE)";
  if(row.rel==="last"){
    const days=String(row.days??"").trim();
    if(!/^\d{1,4}$/.test(days)||!Number(days))return {problem:"days"};
    from=`$run_date - INTERVAL '${Number(days)-1} DAY'`;
  }
  if(kind==="time")return {sql:`(${col} >= ${from} AND ${col} < ${condDayEnd("$run_date")})`};
  return {sql:row.rel==="day"?`${col} = $run_date`:`${col} BETWEEN ${from} AND $run_date`};
}
export function condWords(sql: string, say: { month: string; runDate: string; lastDays: (n: number) => string }) {
  const col='"((?:[^"]|"")*)"', day="\\$run_date";
  const from=`(${day}(?: - INTERVAL '(\\d+) DAY')?|CAST\\(date_trunc\\('month', ${day}\\) AS DATE\\))`;
  const words = (name: string, start: string, n?: string) => {
    name=name.replaceAll('""','"');
    if(start.startsWith("CAST"))return name + ": " + say.month;
    return n === undefined ? name + " = " + say.runDate : name + ": " + say.lastDays(Number(n) + 1);
  };
  return sql
    .replace(new RegExp(`\\(${col} >= ${from} AND "\\1" < ${day} \\+ INTERVAL '1 DAY'\\)`,"g"),
      (_, name, start, n) => words(name, start, n))
    .replace(new RegExp(`${col} BETWEEN ${from} AND ${day}`,"g"),(_, name, start, n) => words(name, start, n))
    .replace(new RegExp(`${col} = ${day}(?!\\w)`,"g"),(_, name) => words(name, "$run_date"));
}
export function condSQL(state: { match: string; rows: Row[] }) {
  let problem = null as null | { index: number; code: string };
  const done: string[] = [];
  state.rows.forEach((row,index)=>{
    const result=condRow(row);
    if(result.sql)done.push(result.sql);
    else problem??={index,code:result.problem!};
  });
  return {sql:done.join(state.match==="any"?" OR ":" AND "),problem};
}

// ---- the run date, as far as a date row needs it ----
export const rdShift = (day: string, days: number) => new Date(Date.parse(day + "T00:00:00Z") + days * 86400000).toISOString().slice(0, 10);
export function rdToday(zone?: string) {
  const options: Intl.DateTimeFormatOptions = { year: "numeric", month: "2-digit", day: "2-digit", timeZone: zone || "UTC" };
  let format;
  try { format = new Intl.DateTimeFormat("en-CA", options); }
  catch { format = new Intl.DateTimeFormat("en-CA", { ...options, timeZone: "UTC" }); }
  return format.format(new Date());
}
export const rdDefaultDate = (rule: { days_ago?: number; timezone?: string }) => rdShift(rdToday(rule.timezone), -(rule.days_ago || 0));
export const rdShort = (day: string) => day.slice(5);
