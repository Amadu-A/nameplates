/** ZIP Store (UTF-8). Файлы уже сформированы штатными экспортёрами. */
const table=Uint32Array.from({length:256},(_,c)=>{
  for(let j=0;j<8;j++) c=(c>>>1)^((c&1)?0xedb88320:0);
  return c;
});
function crc(data) {
  let n=-1;
  for(const byte of data)n=(n>>>8)^table[(n^byte)&255];
  return n^-1;
}
const le=(v,n=4)=>Array.from({length:n},(_,i)=>(v>>>(8*i))&255);
export function zip(entries) {
  const chunks=[],dir=[];
  let offset=0,size=0;
  for(const [name,data] of entries) {
    const key=new TextEncoder().encode(name);
    const meta=[20,0,0,8,0,0,0,0,33,0,...le(crc(data)),...le(data.length),...le(data.length),...le(key.length,2),0,0];
    const local=Uint8Array.from([80,75,3,4,...meta,...key]);
    const record=Uint8Array.from([80,75,1,2,20,0,...meta,...Array(10).fill(0),...le(offset),...key]);
    chunks.push(local,data);
    dir.push(record);
    offset+=local.length+data.length;
    size+=record.length;
    if(offset>256*1024*1024)throw Error('Разделите архив на несколько частей');
  }
  const end=Uint8Array.from([80,75,5,6,0,0,0,0,...le(entries.length,2),...le(entries.length,2),...le(size),...le(offset),0,0]);
  return new Blob([...chunks,...dir,end],{type:'application/zip'});
}
