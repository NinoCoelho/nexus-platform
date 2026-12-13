import{j as e}from"./jsx-runtime-D_zvdyIk.js";import{r as g}from"./index-C-CA58O5.js";import"./index-iu0WRoUL.js";import"./Button-276eYFWK.js";import"./index-If2PvVM5.js";const t=g.forwardRef(function({label:a,help:i,error:s,className:B="",id:C,...E},_){const T=g.useId(),d=C??T,u=e.jsx("input",{ref:_,id:d,className:`input ${s?"invalid":""} ${B}`,"aria-invalid":s?!0:void 0,"aria-describedby":s||i?`${d}-desc`:void 0,...E});return!a&&!i&&!s?u:e.jsxs("div",{className:"field",children:[a&&e.jsx("label",{htmlFor:d,children:a}),u,(s||i)&&e.jsx("span",{id:`${d}-desc`,className:s?"error-text":"help",children:s||i})]})});t.__docgenInfo={description:"",methods:[],displayName:"Input",props:{label:{required:!1,tsType:{name:"string"},description:""},help:{required:!1,tsType:{name:"string"},description:""},error:{required:!1,tsType:{name:"string"},description:""},className:{defaultValue:{value:'""',computed:!1},required:!1}},composes:["InputHTMLAttributes"]};function r({tone:n,children:a}){return e.jsx("span",{className:`badge ${n??""}`,children:a})}function m({style:n}){return e.jsx("div",{className:"skeleton",style:n,"aria-hidden":!0})}function N({message:n,action:a}){return e.jsxs("div",{className:"empty",children:[e.jsx("p",{children:n}),a&&e.jsx("button",{className:"btn btn-secondary compact",onClick:a.onClick,children:a.label})]})}r.__docgenInfo={description:"",methods:[],displayName:"Badge",props:{tone:{required:!1,tsType:{name:"union",raw:'"success" | "warning" | "danger" | "accent"',elements:[{name:"literal",value:'"success"'},{name:"literal",value:'"warning"'},{name:"literal",value:'"danger"'},{name:"literal",value:'"accent"'}]},description:""},children:{required:!0,tsType:{name:"ReactNode"},description:""}}};m.__docgenInfo={description:"",methods:[],displayName:"Skeleton",props:{style:{required:!1,tsType:{name:"ReactCSSProperties",raw:"React.CSSProperties"},description:""}}};N.__docgenInfo={description:"",methods:[],displayName:"EmptyState",props:{message:{required:!0,tsType:{name:"string"},description:""},action:{required:!1,tsType:{name:"signature",type:"object",raw:"{ label: string; onClick: () => void }",signature:{properties:[{key:"label",value:{name:"string",required:!0}},{key:"onClick",value:{name:"signature",type:"function",raw:"() => void",signature:{arguments:[],return:{name:"void"}},required:!0}}]}},description:""}}};const D={title:"Primitives/Inputs & States"},o={render:()=>e.jsxs("div",{style:{display:"grid",gap:16,maxWidth:360},children:[e.jsx(t,{label:"Email",placeholder:"voce@empresa.com"}),e.jsx(t,{label:"Com ajuda",help:"Usamos esse email para convites.",placeholder:"voce@empresa.com"}),e.jsx(t,{label:"Com erro",error:"Email inválido",defaultValue:"foo@"}),e.jsx(t,{label:"Desabilitado",disabled:!0,placeholder:"desabilitado"})]})},l={render:()=>e.jsxs("div",{style:{display:"flex",gap:8},children:[e.jsx(r,{children:"default"}),e.jsx(r,{tone:"success",children:"success"}),e.jsx(r,{tone:"warning",children:"warning"}),e.jsx(r,{tone:"danger",children:"danger"}),e.jsx(r,{tone:"accent",children:"accent"})]})},c={render:()=>e.jsxs("div",{style:{display:"grid",gap:8,maxWidth:420},children:[e.jsx(m,{style:{height:20,width:"40%"}}),e.jsx(m,{style:{height:20,width:"80%"}}),e.jsx(m,{style:{height:20,width:"60%"}})]})},p={render:()=>e.jsx(N,{message:"Nenhum arquivo no vault ainda.",action:{label:"Criar primeiro arquivo",onClick:()=>{}}})};var h,y,v;o.parameters={...o.parameters,docs:{...(h=o.parameters)==null?void 0:h.docs,source:{originalSource:`{
  render: () => <div style={{
    display: "grid",
    gap: 16,
    maxWidth: 360
  }}>
      <Input label="Email" placeholder="voce@empresa.com" />
      <Input label="Com ajuda" help="Usamos esse email para convites." placeholder="voce@empresa.com" />
      <Input label="Com erro" error="Email inválido" defaultValue="foo@" />
      <Input label="Desabilitado" disabled placeholder="desabilitado" />
    </div>
}`,...(v=(y=o.parameters)==null?void 0:y.docs)==null?void 0:v.source}}};var x,f,j;l.parameters={...l.parameters,docs:{...(x=l.parameters)==null?void 0:x.docs,source:{originalSource:`{
  render: () => <div style={{
    display: "flex",
    gap: 8
  }}>
      <Badge>default</Badge>
      <Badge tone="success">success</Badge>
      <Badge tone="warning">warning</Badge>
      <Badge tone="danger">danger</Badge>
      <Badge tone="accent">accent</Badge>
    </div>
}`,...(j=(f=l.parameters)==null?void 0:f.docs)==null?void 0:j.source}}};var b,S,I;c.parameters={...c.parameters,docs:{...(b=c.parameters)==null?void 0:b.docs,source:{originalSource:`{
  render: () => <div style={{
    display: "grid",
    gap: 8,
    maxWidth: 420
  }}>
      <Skeleton style={{
      height: 20,
      width: "40%"
    }} />
      <Skeleton style={{
      height: 20,
      width: "80%"
    }} />
      <Skeleton style={{
      height: 20,
      width: "60%"
    }} />
    </div>
}`,...(I=(S=c.parameters)==null?void 0:S.docs)==null?void 0:I.source}}};var w,k,q;p.parameters={...p.parameters,docs:{...(w=p.parameters)==null?void 0:w.docs,source:{originalSource:`{
  render: () => <EmptyState message="Nenhum arquivo no vault ainda." action={{
    label: "Criar primeiro arquivo",
    onClick: () => {}
  }} />
}`,...(q=(k=p.parameters)==null?void 0:k.docs)==null?void 0:q.source}}};const U=["InputStates","Badges","Skeletons","Empty"];export{l as Badges,p as Empty,o as InputStates,c as Skeletons,U as __namedExportsOrder,D as default};
