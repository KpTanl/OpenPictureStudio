struct Params { output:vec4<u32>, source:vec4<u32>, auxiliary:vec4<u32>, field:vec4<u32>, extra:vec4<u32>, args:array<vec4<f32>,12> };
@group(0) @binding(0) var<storage,read> source:array<vec4<f32>>;
@group(0) @binding(1) var<storage,read> lut:array<vec4<f32>>;
@group(0) @binding(2) var<storage,read> grid:array<vec4<f32>>;
@group(0) @binding(3) var<storage,read> extra:array<vec4<f32>>;
@group(0) @binding(4) var<storage,read_write> result:array<vec4<f32>>;
@group(0) @binding(5) var<storage,read> data:array<f32>;
@group(0) @binding(6) var<uniform> p:Params;
// 参数下标同 src/core/filters/pack.py；其后 24、25 是这一块在整幅里的起点，26、27 是整幅宽高，28 是 LUT 格点数，
// 29、30 是柔光网格的格数，31、32 是网格从整幅第几格起。模式在 p.output.z：0 出图，1 缩进网格，2、3 网格上横、竖模糊
fn arg(i:u32)->f32 {return p.args[i/4u][i%4u];}
fn at(q:vec2<u32>,s:vec4<u32>)->u32 {return s.w+min(q.y,s.y-1u)*s.z+min(q.x,s.x-1u);}
fn encode1(v:f32)->f32 {if v<=.0031308 {return v*12.92;} return 1.055*pow(v,1.0/2.4)-.055;}
fn decode1(v:f32)->f32 {if v<=.04045 {return v/12.92;} return pow((v+.055)/1.055,2.4);}
fn encode(v:vec3<f32>)->vec3<f32> {return vec3<f32>(encode1(v.x),encode1(v.y),encode1(v.z));}
fn decode(v:vec3<f32>)->vec3<f32> {return vec3<f32>(decode1(v.x),decode1(v.y),decode1(v.z));}
fn luma(c:vec3<f32>)->f32 {return dot(c,vec3<f32>(.2126,.7152,.0722));}
fn cell(r:u32,g:u32,b:u32,n:u32)->vec3<f32> {return lut[at(vec2<u32>(r,b*n+g),p.auxiliary)].rgb;}
// 四面体插值；c 已夹到 0–1，走法与 filter.rs 相同
fn sample(c:vec3<f32>,n:u32)->vec3<f32> {
    let position=c*f32(n-1u);
    let base=min(vec3<u32>(floor(position)),vec3<u32>(n-2u));
    let f=position-vec3<f32>(base);
    let r=base.x;let g=base.y;let b=base.z;
    let c000=cell(r,g,b,n);let c111=cell(r+1u,g+1u,b+1u,n);
    var first:vec3<f32>;var second:vec3<f32>;var w:vec3<f32>;
    if f.x>f.y {
        if f.y>f.z {first=cell(r+1u,g,b,n);second=cell(r+1u,g+1u,b,n);w=vec3<f32>(f.x,f.y,f.z);}
        else if f.x>f.z {first=cell(r+1u,g,b,n);second=cell(r+1u,g,b+1u,n);w=vec3<f32>(f.x,f.z,f.y);}
        else {first=cell(r,g,b+1u,n);second=cell(r+1u,g,b+1u,n);w=vec3<f32>(f.z,f.x,f.y);}
    } else if f.z>f.y {first=cell(r,g,b+1u,n);second=cell(r,g+1u,b+1u,n);w=vec3<f32>(f.z,f.y,f.x);}
    else if f.z>f.x {first=cell(r,g+1u,b,n);second=cell(r,g+1u,b+1u,n);w=vec3<f32>(f.y,f.z,f.x);}
    else {first=cell(r,g+1u,b,n);second=cell(r+1u,g+1u,b,n);w=vec3<f32>(f.y,f.x,f.z);}
    return c000+w.x*(first-c000)+w.y*(second-first)+w.z*(c111-second);
}
// 逐点的调色部分：线性进、线性出。显示编码下依次查 LUT、色彩分级、褪色，算法同 filter.rs
fn color(linear:vec3<f32>)->vec3<f32> {
    var e=encode(linear);
    let n=u32(arg(28u));
    if arg(0u)>0.0&&n>=2u {
        let clamped=clamp(e,vec3<f32>(0.0),vec3<f32>(1.0));
        let mapped=sample(clamped,n);
        let over=luma(e-clamped);
        e=e+arg(0u)*(mapped+over-e);
    }
    let s=vec3<f32>(arg(1u),arg(2u),arg(3u));let m=vec3<f32>(arg(4u),arg(5u),arg(6u));let h=vec3<f32>(arg(7u),arg(8u),arg(9u));
    if any(s!=vec3<f32>(0.0))||any(m!=vec3<f32>(0.0))||any(h!=vec3<f32>(0.0)) {
        let y=clamp(luma(e),0.0,1.0);
        let t=select(0.0,pow(y,arg(10u)),y>0.0);
        e=e+(1.0-t)*(1.0-t)*s+2.0*t*(1.0-t)*m+t*t*h;
    }
    let fade=arg(11u);
    if fade>0.0 {e=fade+e*(1.0-fade);}
    return decode(e);
}
// 颗粒的整数哈希，常数与 filter.rs 相同
fn hash(x:u32,y:u32)->f32 {
    var h=(x*0x8da6b343u)^(y*0xd8163841u);
    h=h^(h>>16u);h=h*0x7feb352du;h=h^(h>>15u);h=h*0x846ca68bu;h=h^(h>>16u);
    let sum=(h&255u)+((h>>8u)&255u)+((h>>16u)&255u)+(h>>24u);
    return (f32(sum)-510.0)/510.0;
}
fn ease(t:f32)->f32 {return t*t*(3.0-2.0*t);}
fn grain(x:f32,y:f32,inverse:f32)->f32 {
    let u=x*inverse;let v=y*inverse;
    let g=floor(vec2<f32>(u,v));
    let wx=ease(u-g.x);let wy=ease(v-g.y);
    let i=vec2<u32>(g);
    let value=(1.0-wx)*(1.0-wy)*hash(i.x,i.y)+wx*(1.0-wy)*hash(i.x+1u,i.y)+(1.0-wx)*wy*hash(i.x,i.y+1u)+wx*wy*hash(i.x+1u,i.y+1u);
    return value/sqrt(((1.0-wx)*(1.0-wx)+wx*wx)*((1.0-wy)*(1.0-wy)+wy*wy));
}
// 暗角和颗粒：c 是调色和柔光之后的线性值，x、y 是像素中心的整幅坐标
fn finish(linear:vec3<f32>,x:f32,y:f32)->vec3<f32> {
    var c=linear;
    if arg(16u)!=0.0 {
        let full=vec2<f32>(arg(26u),arg(27u));
        let d=(vec2<f32>(x,y)-full*.5)*(1.0/max(1.0,min(full.x,full.y)));
        let weight=ease(clamp((length(d)-arg(17u)*.5)/arg(18u),0.0,1.0));
        c=c*exp2(weight*arg(16u));
    }
    if arg(19u)>0.0 {
        var e=encode(c);
        let t=clamp(luma(e),0.0,1.0);
        e=e+grain(x,y,arg(20u))*arg(19u)*4.0*t*(1.0-t);
        c=decode(e);
    }
    return c;
}
// 柔光取亮部：亮度过阈值后平滑过渡，写法同 filter.rs
fn bright(c:vec3<f32>)->vec3<f32> {
    let weight=ease(clamp((luma(c)-.4)/.6,0.0,1.0));
    return max(c,vec3<f32>(0.0))*weight;
}
// 一个线程管一个格子：这批输入从网格行的开头起，格子里每个像素算完调色部分取亮部，取平均
fn reduce(q:vec2<u32>)->vec3<f32> {
    let cell=u32(arg(21u));
    let x0=q.x*cell;let x1=min(x0+cell,p.source.x);
    let y0=q.y*cell;let y1=min(y0+cell,p.source.y);
    var sum=vec3<f32>(0.0);
    for(var y=y0;y<y1;y++) {
        for(var x=x0;x<x1;x++) {
            let pixel=source[at(vec2<u32>(x,y),p.source)];
            sum+=bright(color(pixel.rgb))*pixel.a;
        }
    }
    return sum/f32((x1-x0)*(y1-y0));
}
// 网格上的一遍盒式模糊：窗口在边上截断，按实际格数取平均
fn blur(q:vec2<u32>,horizontal:bool)->vec3<f32> {
    let radius=u32(arg(22u));
    let position=select(q.y,q.x,horizontal);
    let length=select(p.output.y,p.output.x,horizontal);
    let low=select(0u,position-radius,position>=radius);
    let high=min(position+radius,length-1u);
    var sum=vec3<f32>(0.0);
    for(var n=low;n<=high;n++) {sum+=source[at(select(vec2<u32>(q.x,n),vec2<u32>(n,q.y),horizontal),p.source)].rgb;}
    return sum/f32(high-low+1u);
}
// 整幅坐标 (x, y)（像素中心）处在网格上双线性取柔光；超出网格时取边上的格子
fn glow(x:f32,y:f32)->vec3<f32> {
    let first=vec2<f32>(arg(31u),arg(32u));
    let size=vec2<u32>(u32(arg(29u)),u32(arg(30u)));
    let u=clamp(vec2<f32>(x,y)/arg(21u)-.5,first,first+vec2<f32>(size)-1.0);
    let base=floor(u);let f=u-base;
    let i0=vec2<u32>(base-first);let i1=min(i0+1u,size-1u);
    let a=grid[at(i0,p.field)].rgb;let b=grid[at(vec2<u32>(i1.x,i0.y),p.field)].rgb;
    let c=grid[at(vec2<u32>(i0.x,i1.y),p.field)].rgb;let d=grid[at(i1,p.field)].rgb;
    return (a*(1.0-f.x)+b*f.x)*(1.0-f.y)+(c*(1.0-f.x)+d*f.x)*f.y;
}
@compute @workgroup_size(8,8)
fn main(@builtin(global_invocation_id) id:vec3<u32>) {
    _=&extra;_=&data;
    if any(id.xy>=p.output.xy) {return;}
    let q=id.xy;
    var value:vec4<f32>;
    switch p.output.z {
        case 1u:{value=vec4<f32>(reduce(q),1.0);}
        case 2u:{value=vec4<f32>(blur(q,true),1.0);}
        case 3u:{value=vec4<f32>(blur(q,false),1.0);}
        default:{
            let s=source[at(q,p.source)];
            let x=f32(u32(arg(24u))+q.x)+.5;let y=f32(u32(arg(25u))+q.y)+.5;
            var c=color(s.rgb);
            if arg(12u)>0.0 {c=c+arg(12u)*vec3<f32>(arg(13u),arg(14u),arg(15u))*glow(x,y);}
            value=vec4<f32>(finish(c,x,y),s.a);
        }
    }
    result[q.y*p.output.x+q.x]=value;
}
