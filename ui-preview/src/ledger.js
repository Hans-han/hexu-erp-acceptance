export const dec = n => '2026-12-' + String(n).padStart(2,'0');
export const labels = {receive:'收',pay:'付'};
// All ledger amounts are integer cents. A sale is never treated as a receipt.
const ledgers = {
  receive: [
    ['山野研究所','YS-1201',1,10,824000,[[8,496000]]],
    ['有间好物','YS-1203',3,16,1275600,[[5,400000],[12,260000]]],
    ['禾木生活','YS-1207',7,18,482000,[]],
    ['山野研究所','YS-1210',10,25,361600,[]],
    ['有间好物','YS-1202',2,11,744000,[[9,744000]]],
    ['禾木生活','YS-1204',4,12,184200,[[12,184200]]],
  ],
  pay: [
    ['柚白个护','YF-1203',3,16,724000,[[7,240000]]],
    ['栖木家居','YF-1206',6,20,381600,[]],
    ['清风日用','YF-1208',8,22,295000,[[10,100000]]],
    ['云涧茶业','YF-1202',2,11,591000,[[6,300000],[9,291000]]],
  ],
};

export function ledgerRows(view, day) {
  return ledgers[view].filter(row=>dec(row[2])<=day).map(([name,no,start,due,amount,events])=>{
    const payments=events.filter(([d])=>dec(d)<=day);
    const paid=payments.reduce((sum,[,value])=>sum+value,0);
    const left=amount-paid;
    const state=!left?'已结清':dec(due)<day?'已逾期':'待'+labels[view];
    return {name,no,start:dec(start),due:dec(due),amount,paid,left,state,payments};
  });
}
