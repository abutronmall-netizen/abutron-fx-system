// Tests the APEX extension without a browser, Vue modification or MT5 connection.
const fs=require('fs'), vm=require('vm'), assert=require('assert');
const src=fs.readFileSync('/opt/apex/deriv-portal/static/menu.js','utf8');
class Node {
  constructor(tag,text=''){
    this.tag=tag;this.textContent=text;this.childNodes=[];
    this.attrs={};this.handlers={};this.style={setProperty(){}};
    this.className=tag==='li'?'ant-dropdown-menu-item':'';
    this.classList={toggle:(name,on)=>{this.className=this.className.split(' ').filter(x=>x!==name).concat(on?[name]:[]).join(' ')}};
  }
  append(...children){for(let c of children){c.parent=this;this.childNodes.push(c)}}
  appendChild(child){this.append(child)}
  after(child){const list=this.parent.childNodes;list.splice(list.indexOf(this)+1,0,child);child.parent=this}
  hasAttribute(k){return k in this.attrs}
  setAttribute(k,v){this.attrs[k]=v}
  addEventListener(t,fn){this.handlers[t]=fn}
  querySelector(s){
    if(s==='.ba-rail-group')return this.railGroup;
    if(s==='.ba-detail')return this.detail;
    if(s==='.ba-rail-label strong')return this.counter;
    if(s.includes('data-apex-deriv-rail'))return this.childNodes.find(c=>c.hasAttribute('data-apex-deriv-rail'))??null;
    if(s.includes('data-apex-deriv-dropdown'))return this.childNodes.find(c=>c.hasAttribute('data-apex-deriv-dropdown'))??null;
    if(s.includes('data-apex-deriv-frame'))return this.childNodes.find(c=>c.hasAttribute('data-apex-deriv-frame'))??null;
    return null;
  }
  querySelectorAll(s) {
    if(s===':scope > li')return this.childNodes.filter(c=>c.tag==='li');
    if(s.startsWith('button.ba-provider-row:not('))return this.childNodes.filter(c=>c.tag==='button'&&!c.hasAttribute('data-apex-deriv-rail'));
    return [];
  }
}
const group=new Node('section');
const counter=new Node('strong','2');group.counter=counter;
const a=new Node('button','Alpaca Markets');a.className='ba-provider-row';
const b=new Node('button','Interactive Brokers');b.className='ba-provider-row';group.append(a,b);
const detail=new Node('main');
const page=new Node('div');page.railGroup=group;page.detail=detail;
const menu=new Node('ul');const m1=new Node('li','Crypto exchanges'),m2=new Node('li','Alpaca Markets'),m3=new Node('li','Interactive Brokers');menu.append(m1,m2,m3);
const doc={
  readyState:'complete',body:new Node('body'),head:new Node('head'),
  getElementById:()=>null,createElement:t=>new Node(t),
  querySelector:s=>s==='.broker-accounts'?page:null,
  querySelectorAll:s=>s==='ul.ant-dropdown-menu'?[menu]:[],
  addEventListener:()=>{}
};
const location={hash:'<REDACTED>',assign(next){this.navigated=next}};
const sandbox={document:doc,location,window:{addEventListener(){}},
  MutationObserver:class{observe(){}},requestAnimationFrame:fn=>fn()};
vm.runInNewContext(src,sandbox);
assert.equal(group.childNodes.length,3,'rail row should be appended');
assert.equal(group.childNodes[2].childNodes[1].childNodes[0].textContent,'Deriv MT5 DEMO');
assert.equal(counter.textContent,'3');
assert.equal(menu.childNodes.length,4);
assert.equal(menu.childNodes[3].childNodes[1].textContent,'Deriv MT5 DEMO');
const event={preventDefault(){},stopPropagation(){},stopImmediatePropagation(){}};
menu.childNodes[3].handlers.click(event);
assert.equal(page.attrs['data-apex-deriv-active'],'true');
assert.equal(detail.childNodes.length,1);
assert.equal(detail.childNodes[0].src,'/apex/deriv/?embedded=1');
assert.equal(location.navigated,undefined,'must stay in Account Center');
page.handlers.click({target:{closest:()=>a}});
assert.equal(page.attrs['data-apex-deriv-active'],'false');
console.log('PASS: rail entry; dropdown entry; single iframe; stays in Account Center; selects native broker to restore');
