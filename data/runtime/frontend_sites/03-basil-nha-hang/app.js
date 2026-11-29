'use strict';

// ĐỔI KHÁCH HÀNG: sửa name và type trong STORE.
const STORE = {
  "name": "basil.",
  "type": "Nhà hàng món xanh",
  "theme": "basil"
};

// SỬA SẢN PHẨM: mỗi id phải duy nhất, price là số VND; danh mục tự sinh từ category.
// kind chọn một loại minh họa trong hàm artwork, color là mã màu HEX.
const PRODUCTS = [
  {
    "id": 1,
    "name": "Bowl xanh nhà basil",
    "category": "Món chính",
    "kind": "bowl",
    "color": "#719867",
    "price": 89000,
    "description": "Rau lá, bơ, cà chua và hạt ngũ cốc trong một tô đầy màu sắc.",
    "badge": "Được yêu thích"
  },
  {
    "id": 2,
    "name": "Pasta sốt cà chua",
    "category": "Món chính",
    "kind": "pasta",
    "color": "#df994c",
    "price": 109000,
    "description": "Mì Ý, sốt cà chua và chút lá xanh thơm nhẹ.",
    "badge": ""
  },
  {
    "id": 3,
    "name": "Salad mùa nắng",
    "category": "Ăn nhẹ",
    "kind": "salad",
    "color": "#b0b16d",
    "price": 69000,
    "description": "Rau xanh giòn, cà chua và các lát củ tươi mát.",
    "badge": "Mới"
  },
  {
    "id": 4,
    "name": "Burger vườn xanh",
    "category": "Món chính",
    "kind": "burger",
    "color": "#c78a5a",
    "price": 99000,
    "description": "Bánh mềm, nhân rau củ và các lớp màu hấp dẫn.",
    "badge": ""
  },
  {
    "id": 5,
    "name": "Toast bơ hạt",
    "category": "Ăn nhẹ",
    "kind": "toast",
    "color": "#93a164",
    "price": 65000,
    "description": "Bánh mì nướng phủ bơ cùng những hạt nhỏ giòn vui.",
    "badge": "Được yêu thích"
  },
  {
    "id": 6,
    "name": "Bánh pancake mật",
    "category": "Ăn nhẹ",
    "kind": "pancake",
    "color": "#c68b67",
    "price": 75000,
    "description": "Chồng bánh nhỏ với sốt mật và quả mọng minh họa.",
    "badge": ""
  },
  {
    "id": 7,
    "name": "Matcha mát lành",
    "category": "Đồ uống",
    "kind": "drink",
    "color": "#a8b97c",
    "price": 49000,
    "description": "Sắc xanh matcha dịu mắt trong ly đá mát lạnh.",
    "badge": "Mới"
  },
  {
    "id": 8,
    "name": "Trà đào vườn nhỏ",
    "category": "Đồ uống",
    "kind": "drink",
    "color": "#bd7464",
    "price": 45000,
    "description": "Trà đào sắc hồng cam cùng lát quả tươi vui.",
    "badge": ""
  }
];


function artwork(kind, color, dark = false, transparent = false) {
 const bg = dark ? '#2d322b' : '#eeeee6';
 const pale = dark ? '#41483b' : '#f8f6ed';
 const ink = '#38443b';
 const shapes = {
 shirt: '<path d="m123 85 50-26q27 20 54 0l50 26 52 70-49 37-25-34v155H145V158l-25 34-49-37Z" fill="C" stroke="#37483c" stroke-opacity=".18" stroke-width="2"/><path d="M173 59q27 44 54 0" fill="none" stroke="#344439" stroke-opacity=".35" stroke-width="5"/><path d="M148 300h104M102 161l20 14M278 175l20-14" stroke="#344439" stroke-opacity=".22" stroke-width="3"/><path d="M193 113v123" stroke="white" stroke-opacity=".14" stroke-width="4"/>',
 sweater: '<path d="m126 89 48-27q26 19 52 0l48 27 55 162-47 18-28-96v142H146V173l-28 96-47-18Z" fill="C"/><path d="M173 63q27 35 54 0M151 300h98M77 240l43 15M280 255l43-15" fill="none" stroke="#263b2e" stroke-opacity=".4" stroke-width="8"/><path d="M162 115v172m15-178v178m15-173v173m16-173v173m15-178v178m15-172v172" stroke="white" stroke-opacity=".23" stroke-width="2"/>',
 pants:'<path d="M137 55h126l12 127 10 154h-63l-22-181-22 181h-63l10-154Z" fill="C"/><path d="M137 74h126M200 74v74M151 85q0 35-24 42m122-42q0 35 24 42M121 321h56M223 321h56" stroke="#263b2e" stroke-opacity=".38" fill="none" stroke-width="2"/><circle cx="200" cy="65" r="3" fill="#b9ad87"/>',
 shorts:'<path d="M128 97h144l18 165h-77l-13-94-13 94h-77Z" fill="C"/><path d="M128 114h144M200 114v52M146 125q-4 31-25 40m133-40q4 31 25 40M116 248h71m26 0h71" stroke="#39483c" stroke-opacity=".33" fill="none" stroke-width="3"/>',
 bag:'<path d="M112 121h176l17 182q-105 25-210 0Z" fill="C"/><path d="M151 132V98q0-73 49-73t49 73v34" stroke="#7d694b" fill="none" stroke-width="13"/><path d="M110 137h180M111 288q89 16 178 0" stroke="#6e634b" stroke-opacity=".25" stroke-width="2"/><path d="M163 189h74v71h-74Z" fill="#f4e6d0" fill-opacity=".5"/><path d="m182 237 18-33 18 33m-29-10h22" stroke="#76694e" stroke-width="3" fill="none"/>',
 jacket:'<path d="m135 80 38-20h54l38 20 55 173-48 14-29-94v145h-86V173l-29 94-48-14Z" fill="C"/><path d="m173 60 27 39-30 25-17-47m74-17-27 39 30 25 17-47" fill="#f0eee0" fill-opacity=".5"/><path d="M200 101v214M165 186h26v39h-26Zm44 0h26v39h-26Z" stroke="#263b2e" stroke-opacity=".4" fill="none" stroke-width="2"/><circle cx="204" cy="150" r="2.5" fill="#434d3f"/><circle cx="204" cy="250" r="2.5" fill="#434d3f"/>',
 cap:'<path d="M106 205q-5-111 94-111t94 111Z" fill="C"/><path d="M120 204q57-18 139 0l72 41q-98 35-162-1l-63-19Z" fill="C"/><path d="M200 97q-38 21-29 104m29-104q42 21 38 104M107 205q93-22 187 0" stroke="#273c30" stroke-opacity=".35" fill="none" stroke-width="2"/><path d="M176 158h49" stroke="#eee7d7" stroke-width="3"/><circle cx="200" cy="95" r="6" fill="#62725e"/>',
 sneaker:'<path d="M63 230q-1-30 15-76l13-35q33 21 48 25l35-38q18-14 36 7l35 49q26 25 65 34l37 10q24 10 10 39-142 44-294 0Z" fill="C" stroke="#25322c" stroke-opacity=".3" stroke-width="2"/><path d="m153 134 53-18 54 64-60 26-61-27Z" fill="#e4e7d9"/><path d="m73 154 49 36-18 49H65M274 192l-37 39 96-6q-15-15-59-33" fill="#f5f3e6" fill-opacity=".8"/><path d="M59 231q147 28 300-8v28q-144 42-298 0Z" fill="#f4f0dd"/><path d="M61 249q143 30 296-2v15q-148 33-295 1Z" fill="#41473c"/><path d="m164 143 41-12m-32 23 41-12m-31 23 41-12m-30 22 41-12" stroke="#3e4a3f" stroke-width="6" stroke-linecap="round"/><path d="m122 194 39 20 73-24" fill="none" stroke="#3e4a3f" stroke-opacity=".8" stroke-width="9"/><path d="M96 136q-3 22 14 35" stroke="#e9e7d8" stroke-width="7" fill="none"/>',
 boot:'<path d="M82 103h111l15 66 57 31 65 14q29 9 24 39-146 33-289 0l7-92Z" fill="C"/><path d="M78 114h105l7 37-111 0Z" fill="#373e35"/><path d="M64 244q140 28 293-8v28q-150 29-292 0Z" fill="#d9d2b8"/><path d="M65 264h292v16H65Z" fill="#394238"/><path d="M86 279v9m30-9v9m30-9v9m30-9v9m30-9v9m30-9v9m30-9v9m30-9v9m30-9v9" stroke="#394238" stroke-width="12"/><path d="m151 163 44-7m-30 20 40-6m-26 20 39-6m-25 20 39-6" stroke="#e8dfc7" stroke-width="5"/><path d="M94 162v72m26-24h19" fill="none" stroke="#424739" stroke-opacity=".5" stroke-width="3"/>',
 sandal:'<path d="M76 208q25-68 111-59l137 33q44 19 16 60-78 45-218 21-73-12-46-55Z" fill="#434b3b"/><path d="M81 211q-20 35 46 42 136 22 211-18l-4 25q-95 43-217 18-63-14-41-43Z" fill="#ccc7ac"/><path d="m133 150 37 8-20 91-39-8Zm88 13 41 10-14 75-43 8Z" fill="C"/><path d="m130 176 35 9m54 12 39 8" stroke="#e2d9b3" stroke-width="12"/><path d="m130 176 35 9m54 12 39 8" stroke="#515c42" stroke-width="5"/>',
 chair:'<path d="M115 271 102 333m183-62 13 62" stroke="#8f6b4b" stroke-width="12" stroke-linecap="round"/><rect x="107" y="82" width="186" height="173" rx="72" fill="C"/><path d="M96 208q-32-52-43-7v71q0 26 33 26h228q33 0 33-26v-71q-11-45-43 7Z" fill="C"/><rect x="90" y="222" width="220" height="56" rx="24" fill="#ffffff" fill-opacity=".12"/><path d="M123 110q75-23 154 0M110 266h181" fill="none" stroke="#2a4134" stroke-opacity=".22" stroke-width="3"/>',
 sofa:'<path d="m72 274-9 38m263-38 9 38" stroke="#8f6b4b" stroke-width="11"/><rect x="63" y="115" width="274" height="148" rx="33" fill="C"/><path d="M61 211q-26-35-32-5v65q0 24 30 24h282q30 0 30-24v-65q-6-30-32 5Z" fill="C"/><rect x="72" y="215" width="123" height="55" rx="16" fill="#fff" fill-opacity=".17"/><rect x="203" y="215" width="123" height="55" rx="16" fill="#fff" fill-opacity=".17"/><rect x="93" y="143" width="73" height="60" rx="16" fill="#efe0bf" transform="rotate(-8 130 170)"/><rect x="243" y="146" width="67" height="55" rx="15" fill="#607b67" transform="rotate(8 275 170)"/>',
 table:'<path d="m120 189-22 140m182-140 22 140m-108-120v119" stroke="#95704f" stroke-width="12" stroke-linecap="round"/><ellipse cx="200" cy="176" rx="128" ry="47" fill="C"/><path d="M72 176v16q128 80 256 0v-16q-128 81-256 0" fill="#946b4c"/><path d="M98 164q101-32 204 0m-201 14q97-29 197 0" fill="none" stroke="#f4dfc2" stroke-width="2" stroke-opacity=".35"/>',
 lamp:'<ellipse cx="200" cy="318" rx="59" ry="13" fill="#967a55"/><path d="M194 168h12v144h-12Z" fill="#a68b59"/><path d="m144 68-61 131q117 30 234 0L256 68Z" fill="C"/><ellipse cx="200" cy="198" rx="117" ry="23" fill="#f3dba2"/><ellipse cx="200" cy="198" rx="40" ry="11" fill="#ffeec2"/><path d="m155 77-43 114m61-114-23 119m50-119v122m27-122 23 119m-5-119 43 114" stroke="#f9e6bf" stroke-opacity=".25" stroke-width="3"/>',
 vase:'<path d="M174 165q-9-25-5-40h62q4 15-5 40 72 54 54 122-13 44-80 44t-80-44q-18-68 54-122Z" fill="C"/><ellipse cx="200" cy="125" rx="31" ry="8" fill="#7d5d47"/><path d="M201 133q5-75 42-103m-43 102q-27-61-55-78" stroke="#647c51" stroke-width="4" fill="none"/><path d="M223 68q-9-35 28-45 2 31-28 45m-12 25q8-35 37-24-10 24-37 24M170 79q-39 4-38-30 28-3 38 30" fill="#7d9366"/><path d="M148 219q-19 65 11 86" fill="none" stroke="#e4bf97" stroke-width="6" stroke-opacity=".35"/>',
 shelf:'<path d="M106 66h14v265h-14Zm174 0h14v265h-14Z" fill="#947353"/><path d="M95 112h210v13H95Zm0 91h210v13H95Zm0 91h210v13H95Z" fill="C"/><rect x="135" y="61" width="14" height="51" fill="#8d997e"/><rect x="152" y="53" width="15" height="59" fill="#c4ab87"/><path d="m171 65 14-3 14 48-14 3Z" fill="#a16a4c"/><path d="M232 73h34l5 39h-44Z" fill="#e1d4b8"/><path d="M247 78V46m0 12q-25 4-19-19 21-2 19 19m0 6q24 0 20-20-20 1-20 20" stroke="#677e57" fill="#829067" stroke-width="2"/><path d="M143 202v-49h44v49Z" fill="#ad775b"/><ellipse cx="165" cy="153" rx="22" ry="6" fill="#8d614e"/><path d="M226 167h42v36h-42Z" fill="#ddd0b4"/><rect x="132" y="275" width="76" height="18" fill="#84917a"/><rect x="140" y="258" width="68" height="15" fill="#c5a88a"/>',
 rug:'<path d="m117 83 198 31-37 209-198-31Z" fill="C"/><path d="m130 105 161 25-29 171-161-25Z" fill="none" stroke="#f6ecdb" stroke-width="3"/><path d="m143 135 18 132m7-148 18 153m7-148 18 153m7-148 18 153m7-148 18 132" stroke="#9f8b68" stroke-opacity=".4" stroke-width="9"/><path d="m115 83-4-14m26 17-4-14m26 17-4-14m26 17-4-14m26 17-4-14m26 17-4-14m26 17-4-14m26 17-4-14M82 292l-4 16m26-13-4 16m26-13-4 16m26-13-4 16m26-13-4 16m26-13-4 16m26-13-4 16m26-13-4 16m26-13-4 16" stroke="#cbb58d" stroke-width="5"/>',
 stool:'<path d="m136 183-13 139m141-139 13 139m-78-123v128" stroke="#967554" stroke-width="16" stroke-linecap="round"/><ellipse cx="200" cy="166" rx="96" ry="39" fill="C"/><path d="M104 166v26q96 60 192 0v-26q-96 60-192 0" fill="C"/><ellipse cx="200" cy="165" rx="85" ry="30" fill="#e6d5b4" fill-opacity=".25"/>',
 burger:'<ellipse cx="200" cy="294" rx="135" ry="26" fill="#e5e0d1"/><path d="M97 166q10-86 103-86t103 86Z" fill="#dba85e"/><path d="M96 177q35-30 70-4t65 0 72 3l-5 23H101Z" fill="#6d9146"/><rect x="96" y="195" width="208" height="21" rx="10" fill="#bd654a"/><path d="m101 221 45-9 37 12 44-12 73 10-2 12H100" fill="#ebc16b"/><rect x="93" y="234" width="214" height="29" rx="14" fill="#886047"/><path d="M97 270h206q-4 28-33 28H130q-29 0-33-28Z" fill="#daa15c"/><path d="m144 126 5-6m22-11 5 3m27-7 4 5m24-1 5 4m22 15 5-2m-69 6 5 1" stroke="#f9e1a7" stroke-width="4" stroke-linecap="round"/>',
 toast:'<ellipse cx="200" cy="220" rx="148" ry="108" fill="#fdfaf1"/><ellipse cx="200" cy="222" rx="127" ry="89" fill="#e9e8d9"/><path d="m108 155 168-19 25 120-166 23Z" fill="#bb854e" stroke="#9d6b42" stroke-width="7"/><path d="m121 165 146-16 21 96-144 20Z" fill="#ecd3a0"/><path d="m149 188 87-13m-81 27 87-13m-81 27 87-13m-81 27 87-13" stroke="#82a05e" stroke-width="14" stroke-linecap="round"/><path d="m160 182 2 3m19 0 2 3m36-10 2 3m-47 34 2 3m36-10 2 3m22 16 2 3" stroke="#dfcc9b" stroke-width="4"/>',
 pancake:'<ellipse cx="200" cy="270" rx="145" ry="53" fill="#faf7eb"/><ellipse cx="200" cy="261" rx="111" ry="38" fill="#c58d4f"/><ellipse cx="200" cy="245" rx="111" ry="38" fill="#ebc084"/><ellipse cx="200" cy="230" rx="107" ry="36" fill="#c58d4f"/><ellipse cx="200" cy="213" rx="107" ry="36" fill="#edc68b"/><ellipse cx="200" cy="197" rx="102" ry="36" fill="#c58d4f"/><ellipse cx="200" cy="179" rx="102" ry="36" fill="#edc68b"/><path d="M152 165q48-27 97 0 15 30-23 24-7 10-10 58-10 20-18-3v-48q-25 3-46-7Z" fill="#b47b3f"/><path d="m180 150 34-5 10 18-35 7Z" fill="#f5df9e"/><circle cx="252" cy="162" r="14" fill="#9c5a58"/><circle cx="269" cy="177" r="13" fill="#6d667a"/><circle cx="244" cy="187" r="12" fill="#585e71"/>',
 drink:'<path d="m139 104 19 208q42 15 84 0l19-208Z" fill="#f8f9ee" fill-opacity=".6" stroke="#e3e1d2" stroke-width="3"/><path d="m145 142 16 165q39 14 78 0l16-165Z" fill="C"/><path d="m151 203 11 104q38 13 76 0l11-104Z" fill="#f4e3bd" fill-opacity=".5"/><ellipse cx="200" cy="143" rx="55" ry="12" fill="#d3d8b6"/><path d="m165 142 16-12 21 15-17 17Zm40 6 16-17 22 14-11 19Z" fill="#fbf7df" fill-opacity=".65"/><path d="m222 145 27-96" stroke="#7a8a65" stroke-width="8"/><path d="m222 145 27-96" stroke="#dae1bd" stroke-width="3"/><ellipse cx="200" cy="104" rx="61" ry="14" fill="none" stroke="#dfdfd1" stroke-width="4"/><path d="M138 110q-31-41 9-52 28 25-9 52" fill="#dcb079"/><path d="m138 104 10-40" stroke="#f5dca7" stroke-width="3"/>'
 };
 let content = shapes[kind];
 if (['bowl','salad','pasta'].includes(kind)) {
   content = '<circle cx="200" cy="200" r="142" fill="#fcfaf0"/><circle cx="200" cy="200" r="122" fill="#d8dfbc"/>';
   for(let i=0;i<18;i++){const x=200+Math.cos(i*2.4)* (55+i*3),y=200+Math.sin(i*2.4)*(55+i*3);content+='<ellipse cx="'+x+'" cy="'+y+'" rx="27" ry="16" transform="rotate('+(i*38)+' '+x+' '+y+')" fill="'+['#71904c','#8fa65d','#b0bc76'][i%3]+'"/>';}
   if(kind==='pasta'){for(let i=0;i<14;i++){const x=140+(i%4)*32,y=137+Math.floor(i/4)*32;content+='<path d="M'+x+' '+y+'q30-21 34 2t-31 5" stroke="#e6b66c" fill="none" stroke-width="9" stroke-linecap="round"/>';}}
   content+='<path d="M150 125q-57 3-57 57t57 57q-35-57 0-114Z" fill="#b1bc6b"/><path d="M145 139q-36 4-36 43t36 43q-21-43 0-86Z" fill="#e3dfa5"/><ellipse cx="254" cy="171" rx="29" ry="24" fill="#cf7454" transform="rotate(-20 254 171)"/><ellipse cx="254" cy="171" rx="19" ry="14" fill="#e59773" transform="rotate(-20 254 171)"/><circle cx="237" cy="256" r="22" fill="#b9684b"/><circle cx="237" cy="256" r="13" fill="#e29a6f"/><circle cx="158" cy="261" r="19" fill="#e0bd7d"/>';
   for(let i=0;i<12;i++)content+='<ellipse cx="'+(155+(i*37)%113)+'" cy="'+(140+(i*31)%117)+'" rx="3" ry="5" transform="rotate('+i*27+')" fill="#f5e3b6"/>';
 }
 content = (content || shapes.shirt).replaceAll('C',color);
 return '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400" viewBox="0 0 400 400"><defs><radialGradient id="g"><stop stop-color="'+pale+'"/><stop offset="1" stop-color="'+bg+'"/></radialGradient><filter id="shadow" x="-40%" y="-40%" width="180%" height="190%"><feDropShadow dx="0" dy="10" stdDeviation="9" flood-color="#26372d" flood-opacity=".13"/></filter></defs>'+(transparent?'':'<rect width="400" height="400" fill="url(#g)"/>')+'<ellipse cx="200" cy="337" rx="113" ry="12" fill="'+ink+'" opacity=".08"/><g filter="url(#shadow)">'+content+'</g></svg>';
}
function svgURL(svg){return 'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);}
function heroArtwork(){
 const image=(kind,color,x,y,w,h,rotate=0)=>'<image href="'+svgURL(artwork(kind,color,false,true))+'" x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" transform="rotate('+rotate+' '+(x+w/2)+' '+(y+h/2)+')"/>';
 const scene={
 atelier:'<rect width="800" height="700" fill="#e3e5db"/><path d="M100 0v700M350 0v700M600 0v700" stroke="#f3f3ec" stroke-width="2"/><ellipse cx="430" cy="582" rx="270" ry="35" fill="#cdd0bf"/><rect x="105" y="150" width="400" height="410" rx="1" fill="#f0eee5" transform="rotate(-7 305 355)"/>'+image('sweater','#bdc3aa',100,105,445,445,-8)+'<rect x="418" y="375" width="250" height="230" fill="#e9e0cd" transform="rotate(7 543 490)"/>'+image('bag','#d3bd94',410,348,275,275,7)+'<path d="M92 588h240" stroke="#637057" stroke-width="2"/>',
 pulse:'<rect width="800" height="700" fill="#dce96e"/><circle cx="400" cy="350" r="244" fill="none" stroke="#b4c24e" stroke-width="1"/><circle cx="400" cy="350" r="190" fill="none" stroke="#b4c24e" stroke-width="1"/><path d="m-60 530 820-330m-820 380 820-330m-820 380 820-330" stroke="#bfce57" stroke-width="20"/><text x="52" y="595" fill="#a5b548" opacity=".6" font-family="Arial" font-weight="900" font-style="italic" font-size="176">PULSE</text>'+image('sneaker','#f1763c',-10,15,800,700,-20),
 basil:'<rect width="800" height="700" fill="#e3ebd7"/><path d="M0 150h800M0 310h800M0 470h800M0 630h800M160 0v700M320 0v700M480 0v700M640 0v700" stroke="#f7faef" stroke-opacity=".5" stroke-width="2"/><circle cx="400" cy="375" r="258" fill="#d3dfbf"/>'+image('bowl','#719867',73,40,655,655,-12)+'<path d="M104 215q-87-8-44-65 49 8 44 65m610 300q70-24 50 39-58 8-50-39" fill="#6c8f4d"/><path d="M85 197 63 169m666 369 21 8" stroke="#b7caa0" stroke-width="3"/>',
 nest:'<rect width="800" height="700" fill="#e6dfd2"/><rect x="48" y="67" width="272" height="350" fill="#f6f0e2"/><path d="M184 67v350M48 240h272" stroke="#d5c9b4" stroke-width="10"/><path d="m48 315 272-182v40L48 355m0 29L320 202v23L48 407" fill="#fdf9ed"/><path d="M0 490h800v210H0Z" fill="#cbb9a0"/><path d="M0 491h800" stroke="#a58d70" stroke-width="3"/><path d="m70 700 190-210m80 210 65-210m190 210-84-210" stroke="#bba58a" stroke-width="2"/><ellipse cx="410" cy="598" rx="310" ry="65" fill="#e4d8c2"/>'+image('chair','#5d796f',145,185,500,500)+image('table','#b58a60',452,372,300,300)+image('vase','#af7b5d',533,328,140,140)+'<path d="M664 470V178m0 0-69 145h138Z" stroke="#998565" stroke-width="7" fill="#dfcaa2"/><ellipse cx="664" cy="470" rx="44" ry="11" fill="#a8906e"/>'
 };
 return '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="700" viewBox="0 0 800 700">'+scene[STORE.theme]+'</svg>';
}


const $ = selector => document.querySelector(selector);
const money = value => new Intl.NumberFormat('vi-VN', {style:'currency',currency:'VND',maximumFractionDigits:0}).format(value);
const escapeHTML = value => String(value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const normalize = value => value.toLocaleLowerCase('vi').normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/đ/g,'d');
const productById = new Map(PRODUCTS.map(product => [product.id, product]));
const categories = ['Tất cả', ...new Set(PRODUCTS.map(product => product.category))];
// Giỏ chỉ nằm trong bộ nhớ trang. Tải lại trang sẽ xóa giỏ.
// Không có fetch, XHR, cookie, localStorage, API hay thanh toán.
const cart = new Map();
let selectedCategory = 'Tất cả';
let currentDetailId = null;
let toastTimer;

document.title = STORE.name + ' — ' + STORE.type + ' | Demo';
document.querySelectorAll('[data-brand]').forEach(element => { element.textContent = STORE.name; if(element.tagName==='A') element.setAttribute('aria-label',STORE.name+' — Trang chủ'); });
$('#hero-image').alt = 'Hình minh họa bộ sưu tập ' + STORE.name;
$('#hero-image').src = svgURL(heroArtwork());
PRODUCTS.forEach(product => { product.image = svgURL(artwork(product.kind, product.color, STORE.theme === 'pulse')); });

function notify(message) {
 clearTimeout(toastTimer);
 $('#toast').textContent = message;
 $('#toast').classList.add('visible');
 toastTimer = setTimeout(() => { $('#toast').classList.remove('visible'); }, 3200);
}
function openDialog(id) { const dialog = document.getElementById(id); if(!dialog.open) dialog.showModal(); document.body.classList.add('dialog-open'); }
function closeDialog(id) { document.getElementById(id).close(); }
document.querySelectorAll('dialog').forEach(dialog => {
 dialog.addEventListener('close', () => { if(!document.querySelector('dialog[open]')) document.body.classList.remove('dialog-open'); });
 dialog.addEventListener('click', event => {
   if(event.target !== dialog) return;
   const rect = dialog.getBoundingClientRect();
   if(event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
 });
});
document.addEventListener('click', event => {
 const close = event.target.closest('[data-close]');
 if(close) closeDialog(close.dataset.close);
});
function renderFilters() {
 $('#category-filters').innerHTML = categories.map(category => {
   const count = category === 'Tất cả' ? PRODUCTS.length : PRODUCTS.filter(product => product.category === category).length;
   return '<button type="button" class="filter-button" data-category="'+escapeHTML(category)+'" aria-pressed="'+(category===selectedCategory)+'">'+escapeHTML(category)+'<span aria-hidden="true">'+count+'</span></button>';
 }).join('');
}
function renderProducts() {
 const query = normalize($('#search').value.trim());
 let visible = PRODUCTS.filter(product =>
   (selectedCategory === 'Tất cả' || selectedCategory === product.category) &&
   normalize(product.name+' '+product.description+' '+product.category).includes(query)
 );
 const sort = $('#sort').value;
 if(sort==='price-asc') visible.sort((a,b)=>a.price-b.price);
 if(sort==='price-desc') visible.sort((a,b)=>b.price-a.price);
 if(sort==='name') visible.sort((a,b)=>a.name.localeCompare(b.name,'vi'));
 $('#result-count').textContent = 'Hiển thị '+visible.length+' / '+PRODUCTS.length+' sản phẩm';
 $('#empty-results').hidden = visible.length > 0;
 $('#product-grid').innerHTML = visible.map(product =>
   '<article class="product-card"><div class="product-art"><img src="'+product.image+'" width="400" height="400" alt="Minh họa '+escapeHTML(product.name)+'" loading="lazy">'+
   (product.badge?'<span class="product-badge">'+escapeHTML(product.badge)+'</span>':'')+
   '</div><div class="product-info"><p class="product-category">'+escapeHTML(product.category)+'</p><h3>'+escapeHTML(product.name)+'</h3><p class="product-description">'+escapeHTML(product.description)+'</p><p class="product-price">'+money(product.price)+'</p><div class="product-actions"><button type="button" data-detail="'+product.id+'" aria-label="Xem chi tiết '+escapeHTML(product.name)+'">Xem chi tiết</button><button type="button" class="add-button" data-add="'+product.id+'" aria-label="Thêm '+escapeHTML(product.name)+' vào giỏ">Thêm vào giỏ</button></div></div></article>'
 ).join('');
}
$('#category-filters').addEventListener('click', event => {
 const button = event.target.closest('[data-category]');
 if(!button) return;
 selectedCategory = button.dataset.category;
 document.querySelectorAll('[data-category]').forEach(element => element.setAttribute('aria-pressed',String(element.dataset.category===selectedCategory)));
 renderProducts();
});
$('#search').addEventListener('input', renderProducts);
$('#sort').addEventListener('change', renderProducts);
$('#reset-filters').addEventListener('click', () => {
 selectedCategory='Tất cả'; $('#search').value=''; $('#sort').value='default'; renderFilters(); renderProducts(); $('#search').focus();
});
$('#product-grid').addEventListener('click', event => {
 const add = event.target.closest('[data-add]');
 const detail = event.target.closest('[data-detail]');
 if(add) addToCart(Number(add.dataset.add),1);
 if(detail) showDetail(Number(detail.dataset.detail));
});
function showDetail(id) {
 const product = productById.get(id); if(!product) return;
 currentDetailId = id;
 $('#detail-content').innerHTML = '<div class="detail-layout"><img class="detail-image" width="400" height="400" src="'+product.image+'" alt="Minh họa '+escapeHTML(product.name)+'"><div class="detail-copy"><p class="eyebrow">'+escapeHTML(product.category)+' / CONCEPT DEMO</p><h2 id="detail-title">'+escapeHTML(product.name)+'</h2><p class="detail-price">'+money(product.price)+'</p><p class="detail-description">'+escapeHTML(product.description)+'</p><p class="detail-note">Sản phẩm, hình ảnh và giá đều là minh họa. Giới hạn 99 sản phẩm mỗi loại trong giỏ demo.</p><label class="quantity-label" for="detail-quantity">Số lượng<input type="number" id="detail-quantity" min="1" max="99" step="1" value="1" inputmode="numeric"></label><button class="button primary" type="button" id="detail-add">Thêm vào giỏ</button></div></div>';
 openDialog('detail-dialog');
}
$('#detail-content').addEventListener('click', event => {
 if(!event.target.closest('#detail-add')) return;
 const input = $('#detail-quantity');
 if(!input.reportValidity()) return;
 const quantity = Number(input.value);
 if(!Number.isInteger(quantity) || quantity<1 || quantity>99) return;
 closeDialog('detail-dialog');
 addToCart(currentDetailId,quantity);
});
function addToCart(id,quantity) {
 const product = productById.get(id); if(!product) return;
 const previous = cart.get(id)||0;
 const next = Math.min(99,previous+quantity);
 cart.set(id,next);
 updateCartCount();
 if(previous===99) notify('Giỏ demo giới hạn 99 sản phẩm mỗi loại.');
 else if(previous+quantity>99) notify('Đã thêm '+product.name+'. Số lượng được giới hạn ở 99.');
 else notify('Đã thêm '+quantity+' × '+product.name+' vào giỏ demo.');
}
function cartQuantity() { return [...cart.values()].reduce((sum,quantity)=>sum+quantity,0); }
function cartTotal() { return [...cart.entries()].reduce((sum,[id,quantity])=>sum+productById.get(id).price*quantity,0); }
function updateCartCount() {
 const count = cartQuantity();
 $('#cart-count').textContent = count;
 $('#open-cart').setAttribute('aria-label','Mở giỏ hàng, '+count+' sản phẩm');
 $('#cart-title-count').textContent='('+count+')';
}
function renderCart() {
 $('#cart-confirmation').hidden = true;
 $('#cart-items').hidden = false;
 $('#cart-summary').hidden = cart.size === 0;
 $('#cart-total').textContent = money(cartTotal());
 if(cart.size===0) {
   $('#cart-items').innerHTML='<div class="empty-cart"><span class="empty-symbol" aria-hidden="true">◯</span><h3>Giỏ của bạn đang trống</h3><p>Khám phá bộ sưu tập và thêm một lựa chọn bạn thích.</p><button class="button primary" data-close="cart-dialog">Khám phá sản phẩm</button></div>';
   return;
 }
 $('#cart-items').innerHTML = [...cart.entries()].map(([id,quantity]) => {
   const product = productById.get(id);
   return '<article class="cart-item"><img src="'+product.image+'" width="82" height="96" alt="Minh họa '+escapeHTML(product.name)+'"><div><h3>'+escapeHTML(product.name)+'</h3><p class="cart-item-price">'+money(product.price)+' / sản phẩm</p><div class="cart-item-controls"><div class="quantity-control" role="group" aria-label="Số lượng '+escapeHTML(product.name)+'"><button data-cart-action="decrease" data-id="'+id+'" aria-label="Giảm số lượng '+escapeHTML(product.name)+'" '+(quantity<=1?'disabled':'')+'>−</button><span aria-label="Số lượng hiện tại">'+quantity+'</span><button data-cart-action="increase" data-id="'+id+'" aria-label="Tăng số lượng '+escapeHTML(product.name)+'" '+(quantity>=99?'disabled':'')+'>+</button></div><button class="remove-item" data-cart-action="remove" data-id="'+id+'" aria-label="Xóa '+escapeHTML(product.name)+' khỏi giỏ">Xóa</button></div></div></article>';
 }).join('');
}
$('#open-cart').addEventListener('click', () => { renderCart(); openDialog('cart-dialog'); });
$('#cart-items').addEventListener('click', event => {
 const button = event.target.closest('[data-cart-action]');
 if(!button || button.disabled) return;
 const id=Number(button.dataset.id), action=button.dataset.cartAction;
 if(!cart.has(id)) return;
 if(action==='increase') cart.set(id,Math.min(99,cart.get(id)+1));
 if(action==='decrease') cart.set(id,Math.max(1,cart.get(id)-1));
 if(action==='remove') cart.delete(id);
 updateCartCount(); renderCart();
 const replacement = document.querySelector('[data-cart-action="'+action+'"][data-id="'+id+'"]:not(:disabled)');
 (replacement || $('#cart-dialog [data-close]')).focus();
});
$('#clear-cart').addEventListener('click', () => { cart.clear(); updateCartCount(); renderCart(); $('#cart-items button').focus(); });
$('#demo-checkout').addEventListener('click', () => {
 if(cart.size===0) return;
 const quantity=cartQuantity(), total=cartTotal();
 cart.clear(); updateCartCount();
 $('#cart-items').hidden=true; $('#cart-summary').hidden=true; $('#cart-confirmation').hidden=false;
 $('#confirmation-text').textContent='Bạn vừa trải nghiệm giỏ demo với '+quantity+' sản phẩm, tổng giá minh họa '+money(total)+'. Giỏ đã được làm trống.';
 $('#cart-confirmation button').focus();
});
renderFilters();
renderProducts();
updateCartCount();
