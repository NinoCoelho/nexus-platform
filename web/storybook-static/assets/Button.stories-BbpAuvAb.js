import{j as r}from"./jsx-runtime-D_zvdyIk.js";import{B as a}from"./Button-276eYFWK.js";import"./index-C-CA58O5.js";const B={title:"Primitives/Button",component:a,parameters:{layout:"padded"}},t={render:()=>r.jsxs("div",{style:{display:"flex",gap:12,flexWrap:"wrap"},children:[r.jsx(a,{variant:"primary",children:"Primary"}),r.jsx(a,{variant:"secondary",children:"Secondary"}),r.jsx(a,{variant:"ghost",children:"Ghost"}),r.jsx(a,{variant:"destructive",children:"Destructive"})]})},e={render:()=>r.jsxs("div",{style:{display:"flex",gap:12,alignItems:"center",flexWrap:"wrap"},children:[r.jsx(a,{variant:"primary",size:"compact",children:"Compact 32"}),r.jsx(a,{variant:"primary",children:"Default 36"}),r.jsx(a,{variant:"primary",size:"touch",children:"Touch 44"})]})},n={render:()=>r.jsxs("div",{style:{display:"flex",gap:12,flexWrap:"wrap"},children:[r.jsx(a,{variant:"primary",loading:!0,children:"Loading (largura retida)"}),r.jsx(a,{variant:"secondary",disabled:!0,children:"Disabled"})]})};var i,s,o;t.parameters={...t.parameters,docs:{...(i=t.parameters)==null?void 0:i.docs,source:{originalSource:`{
  render: () => <div style={{
    display: "flex",
    gap: 12,
    flexWrap: "wrap"
  }}>
      <Button variant="primary">Primary</Button>
      <Button variant="secondary">Secondary</Button>
      <Button variant="ghost">Ghost</Button>
      <Button variant="destructive">Destructive</Button>
    </div>
}`,...(o=(s=t.parameters)==null?void 0:s.docs)==null?void 0:o.source}}};var d,p,c;e.parameters={...e.parameters,docs:{...(d=e.parameters)==null?void 0:d.docs,source:{originalSource:`{
  render: () => <div style={{
    display: "flex",
    gap: 12,
    alignItems: "center",
    flexWrap: "wrap"
  }}>
      <Button variant="primary" size="compact">Compact 32</Button>
      <Button variant="primary">Default 36</Button>
      <Button variant="primary" size="touch">Touch 44</Button>
    </div>
}`,...(c=(p=e.parameters)==null?void 0:p.docs)==null?void 0:c.source}}};var l,u,m;n.parameters={...n.parameters,docs:{...(l=n.parameters)==null?void 0:l.docs,source:{originalSource:`{
  render: () => <div style={{
    display: "flex",
    gap: 12,
    flexWrap: "wrap"
  }}>
      <Button variant="primary" loading>Loading (largura retida)</Button>
      <Button variant="secondary" disabled>Disabled</Button>
    </div>
}`,...(m=(u=n.parameters)==null?void 0:u.docs)==null?void 0:m.source}}};const h=["Variants","Sizes","States"];export{e as Sizes,n as States,t as Variants,h as __namedExportsOrder,B as default};
