// Negotiated-congestion (PathFinder) grid router for a 4-layer board. Tracks on F.Cu, In2.Cu, B.Cu; In1.Cu is a plane.
// Grid nodes are track centres. Every clearance is checked from exact pad polygons (static) and from the copper of the
// nets routed so far (dynamic). It never claims success: the KiCad DRC run after it is the judge.
// Input: a plain text job (tools/routing/auto_worker.py writes one). Output: tracks, vias and every unresolved conflict.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <map>
#include <queue>
#include <sstream>
#include <string>
#include <vector>
using namespace std;
typedef pair<double,double> Pt;
static double G=0.1, X0,Y0,X1,Y1; static int NX,NY,N;
static const int L=3;                       // 0 F.Cu, 1 In2.Cu, 2 B.Cu
struct Kind{ double w,clr; int dom; double bar; };      // track width, clearance, domain (the two sides of an isolation gap: 0 or 1)
static vector<Kind> K; static double VD=0.6, VH=0.3, HH=0.25; static vector<int> leaveNets;
struct Pad{ int net; bool thru,npth; vector<Pt> poly; double x0,y0,x1,y1; string name; };
static vector<Pad> pads;
struct Seg{int net,layer; double w; Pt a,b;}; static vector<Seg> fixedSeg;
struct Via{int net; Pt p; bool ownPad;}; static vector<Via> fixedVia;
struct Rect{double x0,y0,x1,y1;}; static vector<Rect> keep, novia; struct Circ{double x,y,r;}; static vector<Circ> circ;
struct Region{int cat; int layer; Rect r; double mul;}; static vector<Region> regions;
struct Net{ string name; int kind,cat; double lc[L]; double via; bool plane; double clr; vector<int> pins; };
static vector<Net> nets;
struct Conn{ int net; int a,b; int kind; int mask; double maxlen; }; // a,b pad index; b=-1 plane; a=-1 auto-join
static vector<Conn> conns;
// Optional soft rule "apart DIST COST n a1..an m b1..bm": a track of one group pays COST times more per mm while it is within DIST (centre to
// centre) of a track or via of the other group, on its own layer and across In2.Cu/B.Cu, which face each other without a plane between them.
struct Apart{ double dist; float cost; vector<char> a,b; vector<vector<uint16_t>> near; }; static vector<Apart> aparts;   // near[layer][node]: how much copper of group b is close
static inline int nid(int ix,int iy){return iy*NX+ix;}
static inline Pt at(int n){return {X0+(n%NX)*G, Y0+(n/NX)*G};}
static double segd(Pt p,Pt a,Pt b){ double dx=b.first-a.first,dy=b.second-a.second,t=dx*dx+dy*dy; t=t>0?((p.first-a.first)*dx+(p.second-a.second)*dy)/t:0; t=max(0.,min(1.,t)); return hypot(p.first-a.first-t*dx,p.second-a.second-t*dy);}
static bool inpoly(Pt p,const vector<Pt>&v){ bool c=false; for(size_t i=0,j=v.size()-1;i<v.size();j=i++) if((v[i].second>p.second)!=(v[j].second>p.second)&&p.first<(v[j].first-v[i].first)*(p.second-v[i].second)/(v[j].second-v[i].second)+v[i].first)c=!c; return c;}
static double polyd(Pt p,const vector<Pt>&v){ if(inpoly(p,v))return 0; double d=1e9; for(size_t i=0,j=v.size()-1;i<v.size();j=i++) d=min(d,segd(p,v[i],v[j])); return d;}
// static maps: owner net (>=0) blocks others, -1 free, -2 blocks everyone
static vector<vector<int16_t>> stT, stV;    // stT[k*L+l][node], stV[k][node]
static vector<vector<uint16_t>> ocT, ocV;   // dynamic counts, same shapes
static vector<vector<float>> hist;          // per layer; hist[3] = via
static inline void blk(int16_t&c,int net){ if(c==-1)c=net; else if(c!=net)c=-2; }
template<class F> static void box(double x0,double y0,double x1,double y1,F f){ int ax=max(0,(int)floor((x0-X0)/G)),bx=min(NX-1,(int)ceil((x1-X0)/G)),ay=max(0,(int)floor((y0-Y0)/G)),by=min(NY-1,(int)ceil((y1-Y0)/G)); for(int y=ay;y<=by;y++)for(int x=ax;x<=bx;x++)f(nid(x,y)); }
static double need(int k,double w,int net){ // centre-to-copper distance that kind k (full width w) must keep from copper of net
  const Kind&a=K[k]; const Kind&b=K[nets[net].kind]; double c=max(a.clr,nets[net].clr); if(a.dom!=b.dom)c=min(a.bar,b.bar); return w/2+c; }
static const double EPS=0.004;
static void buildStatic(){
  stT.assign(K.size()*L,vector<int16_t>(N,-1)); stV.assign(K.size(),vector<int16_t>(N,-1));
  for(size_t k=0;k<K.size();k++){
    for(auto&p:pads){ double rt=need(k,K[k].w,p.net)+EPS, rv=need(k,VD,p.net)+EPS; if(p.npth){rt=K[k].w/2+0.25+EPS;rv=VD/2+0.25+EPS;}
      box(p.x0-rv-.3,p.y0-rv-.3,p.x1+rv+.3,p.y1+rv+.3,[&](int n){ double d=polyd(at(n),p.poly);
        if(d<rt) for(int l=0;l<L;l++) if(l==0||p.thru) blk(stT[k*L+l][n],p.npth?-2:p.net);
        if(d<rv) blk(stV[k][n],p.npth?-2:p.net);
        if(d<VD/2+0.05) stV[k][n]=-2; });              // no via in or against any pad, its own net included
      if(rt>1) box(p.x0-rt,p.y0-rt,p.x1+rt,p.y1+rt,[&](int n){ double d=polyd(at(n),p.poly); if(d<rt) for(int l=0;l<L;l++) if(l==0||p.thru) blk(stT[k*L+l][n],p.net); });
    }
    for(auto&s:fixedSeg){ double rt=need(k,K[k].w,s.net)+s.w/2+EPS, rv=need(k,VD,s.net)+s.w/2+EPS; double x0=min(s.a.first,s.b.first),x1=max(s.a.first,s.b.first),y0=min(s.a.second,s.b.second),y1=max(s.a.second,s.b.second);
      box(x0-rv,y0-rv,x1+rv,y1+rv,[&](int n){ double d=segd(at(n),s.a,s.b); if(d<rt)blk(stT[k*L+s.layer][n],s.net); if(d<rv)blk(stV[k][n],s.net);}); }
    for(auto&v:fixedVia){ double rt=need(k,K[k].w,v.net)+VD/2+EPS, rv=need(k,VD,v.net)+VD/2+EPS; box(v.p.first-rv,v.p.second-rv,v.p.first+rv,v.p.second+rv,[&](int n){ double d=hypot(at(n).first-v.p.first,at(n).second-v.p.second); if(d<rt)for(int l=0;l<L;l++)blk(stT[k*L+l][n],v.net); if(d<rv)blk(stV[k][n],v.net); if(d<VH+HH+EPS)stV[k][n]=-2;}); }
    double ht=K[k].w/2, hv=VD/2;
    for(int n=0;n<N;n++){ Pt q=at(n); double e=min(min(q.first-X0,X1-q.first),min(q.second-Y0,Y1-q.second));
      bool bt=e<0.5+ht-1e-9,bv=e<0.5+hv-1e-9;
      for(auto&r:keep){ double dx=max(max(r.x0-q.first,q.first-r.x1),0.),dy=max(max(r.y0-q.second,q.second-r.y1),0.),d=hypot(dx,dy); if(d<ht+EPS)bt=true; if(d<hv+EPS)bv=true; }
      for(auto&c:circ){ double d=hypot(q.first-c.x,q.second-c.y)-c.r; if(d<ht)bt=true; if(d<hv)bv=true; }
      for(auto&r:novia)if(q.first>r.x0-hv-EPS&&q.first<r.x1+hv+EPS&&q.second>r.y0-hv-EPS&&q.second<r.y1+hv+EPS)bv=true;
      if(bt)for(int l=0;l<L;l++)stT[k*L+l][n]=-2; if(bv)stV[k][n]=-2; }
  }
}
struct Path{ int kind; vector<pair<int,int>> nodes; int viaPlane=-1; bool ok=false; double len=0; }; // nodes (layer,node)
struct Tree{ vector<Path> p; }; static vector<vector<Path>> routed; // per net
static vector<vector<vector<pair<int,int>>>> disc; // radius cache
static map<int,vector<pair<int,int>>> discs;
static const vector<pair<int,int>>& discR(double r){ int key=(int)lround(r*1000); auto it=discs.find(key); if(it!=discs.end())return it->second; vector<pair<int,int>> v; int m=(int)ceil(r/G); for(int y=-m;y<=m;y++)for(int x=-m;x<=m;x++)if(hypot(x*G,y*G)<r)v.push_back({x,y}); return discs[key]=v; }
static void bump(vector<uint16_t>&m,int n,double r,int s){ int x=n%NX,y=n/NX; for(auto&d:discR(r)){int a=x+d.first,b=y+d.second; if(a<0||b<0||a>=NX||b>=NY)continue; m[nid(a,b)]+=s;} }
static void bumpApart(int net,int l,int n,int s){ for(auto&r:aparts)if(r.b[net]){ bump(r.near[l],n,r.dist,s); if(l)bump(r.near[3-l],n,r.dist,s); } }
static void stampPath(int net,const Path&p,int s){
  if(!aparts.empty()){ for(size_t i=0;i<p.nodes.size();i++)bumpApart(net,p.nodes[i].first,p.nodes[i].second,s); }
  double w=K[p.kind].w; vector<int> vias; if(p.viaPlane>=0)vias.push_back(p.viaPlane);
  for(size_t i=0;i<p.nodes.size();i++) if(i&&p.nodes[i].first!=p.nodes[i-1].first)vias.push_back(p.nodes[i].second);
  for(size_t k=0;k<K.size();k++){ if(K[k].dom!=K[nets[net].kind].dom)continue; // the barrier keeps domains apart by geometry
    double c=max(K[k].clr,nets[net].clr); double rtt=K[k].w/2+w/2+c+.006, rvt=VD/2+w/2+c+.006, rtv=K[k].w/2+VD/2+c+.001, rvv=max(VD+c,VH+HH)+.001;
    for(auto&q:p.nodes){ bump(ocT[k*L+q.first],q.second,rtt,s); bump(ocV[k],q.second,rvt,s);}    
    for(int v:vias){ for(int l=0;l<L;l++)bump(ocT[k*L+l],v,rtv,s); bump(ocV[k],v,rvv,s);} }
}
static vector<float> g; static vector<uint32_t> ep; static vector<int32_t> par; static uint32_t epoch=0; static vector<uint32_t> tgt; static uint32_t tep=0;
static const int DX[8]={1,1,0,-1,-1,-1,0,1},DY[8]={0,1,1,1,0,-1,-1,-1};
static vector<vector<vector<float>>> regmul; // [cat][layer][node] empty if none
struct Q{float f; int32_t s; bool operator<(const Q&o)const{return f>o.f;}};
static double PRES=1; static vector<Pt> ownVias;
static double viaGap=1e-6; // a pad going to the plane wants its own via, at least this far from the net's others
static bool viaOK(int k,int net,int n){ int16_t o=stV[k][n]; if(o==-2||(o>=0&&o!=net))return false; Pt q=at(n); for(auto&v:ownVias){double d=hypot(v.first-q.first,v.second-q.second); if((d<VH+HH&&d>1e-6)||d<viaGap)return false;} return true; }
static Path search(int net,int k,int mask,const vector<pair<int,int>>&src,const vector<pair<int,int>>&dst,bool plane,double maxlen,Rect tb){
  Path R; R.kind=k; viaGap=plane?0.8:0; const Net&nt=nets[net]; epoch++; tep++; for(auto&d:dst)tgt[d.first*N+d.second]=tep;
  double mlc=1e9; for(int l=0;l<L;l++)if(mask>>l&1)mlc=min(mlc,nt.lc[l]);
  auto H=[&](int n)->float{ if(plane)return 0; Pt q=at(n); double dx=max(max(tb.x0-q.first,q.first-tb.x1),0.),dy=max(max(tb.y0-q.second,q.second-tb.y1),0.); return mlc*(max(dx,dy)+0.4142*min(dx,dy))*0.999; };
  priority_queue<Q> pq; auto push=[&](int s,float gg,int p,int n){ if(ep[s]!=epoch||gg<g[s]-1e-6f){ep[s]=epoch;g[s]=gg;par[s]=p;pq.push({gg+H(n),s});} };
  for(auto&s:src)if(mask>>s.first&1){ int16_t o=stT[k*L+s.first][s.second]; if(o==-2||(o>=0&&o!=net))continue; push((s.first*N+s.second)*9+8,0,-1,s.second); }
  int fin=-1; int finvia=-1; float best=1e30; vector<const Apart*> ap; for(auto&r:aparts)if(r.a[net])ap.push_back(&r); const auto*rm=nt.cat<(int)regmul.size()?&regmul[nt.cat]:nullptr;
  while(!pq.empty()){ Q q=pq.top();pq.pop(); int s=q.s; int dir=s%9,ln=s/9,l=ln/N,n=ln%N; if(q.f>g[s]+H(n)+1e-4)continue; if(q.f>=best)break;
    if(!plane&&tgt[ln]==tep){fin=s;break;}
    if(plane&&viaOK(k,net,n)){ float c=g[s]+(ocV[k][n]?PRES*2:0)+hist[3][n]; if(c<best){best=c;fin=s;finvia=n;} }
    int x=n%NX,y=n/NX;
    for(int d=0;d<8;d++){ float turn=0; if(dir<8){int t=abs(d-dir); t=min(t,8-t); if(t>2)continue; turn=t==0?0:t==1?0.12:0.6;}
      int a=x+DX[d],b=y+DY[d]; if(a<0||b<0||a>=NX||b>=NY)continue; int m=nid(a,b); int16_t o=stT[k*L+l][m]; if(o==-2||(o>=0&&o!=net))continue;
      float st=(d&1)?0.14142f:0.1f; float mul=nt.lc[l]; if(rm&&!(*rm)[l].empty())mul*=(*rm)[l][m]; for(auto*r:ap)if(r->near[l][m])mul*=1+r->cost;
      float c=st*mul*(1+hist[l][m])+turn; if(ocT[k*L+l][m])c+=PRES*st*10; 
      float ng=g[s]+c; if(maxlen>0&&ng>maxlen)continue; push((l*N+m)*9+d,ng,s,m); }
    if(!plane) { bool ok=false,chk=false; for(int l2=0;l2<L;l2++)if(l2!=l&&(mask>>l2&1)){ if(!chk){ok=viaOK(k,net,n);chk=true;} if(!ok)break; int16_t o=stT[k*L+l2][n]; if(o==-2||(o>=0&&o!=net))continue;
        float c=nt.via+(ocV[k][n]?PRES*2:0)+hist[3][n]; push((l2*N+n)*9+8,g[s]+c,s,n);} }
  }
  if(fin<0)return R; R.ok=true; R.viaPlane=finvia; R.len=g[fin]; for(int s=fin;s>=0;s=par[s]){int ln=s/9; R.nodes.push_back({ln/N,ln%N});} reverse(R.nodes.begin(),R.nodes.end()); return R; }
static vector<vector<pair<int,int>>> padNodes;
static vector<vector<pair<int,int>>> fixNodes; // per net, grid nodes on fixed copper
static vector<vector<pair<vector<int>,vector<pair<int,int>>>>> fixComp; // per net: pads joined by a fixed polyline group + nodes
struct Given{int net,kind,plane;Pt via;vector<pair<int,Pt>> nodes;}; static vector<Given> given;
int main(int argc,char**argv){
  ifstream f(argv[1]); string t; int iters=60; map<string,int> padIx; double t0=0;
  while(f>>t){
    if(t=="board"){f>>X0>>Y0>>X1>>Y1>>G; NX=(int)lround((X1-X0)/G)+1;NY=(int)lround((Y1-Y0)/G)+1;N=NX*NY;}
    else if(t=="iters")f>>iters;
    else if(t=="hole")f>>HH;                       // least distance between two holes, edge to edge; 0.25 mm without this line
    else if(t=="leave"){int n;f>>n;leaveNets.push_back(n);}      // this net gets no tracks in this run; its copper and pads are obstacles for the others
    else if(t=="kind"){Kind k;f>>k.w>>k.clr>>k.dom>>k.bar;K.push_back(k);}
    else if(t=="net"){Net n;f>>n.name>>n.kind>>n.cat>>n.lc[0]>>n.lc[1]>>n.lc[2]>>n.via>>n.plane>>n.clr;nets.push_back(n);}
    else if(t=="pad"){Pad p;int m;f>>p.name>>p.net>>p.thru>>p.npth>>m;p.poly.resize(m);p.x0=p.y0=1e9;p.x1=p.y1=-1e9;for(auto&q:p.poly){f>>q.first>>q.second;p.x0=min(p.x0,q.first);p.x1=max(p.x1,q.first);p.y0=min(p.y0,q.second);p.y1=max(p.y1,q.second);} padIx[p.name]=pads.size(); if(!p.npth)nets[p.net].pins.push_back(pads.size()); pads.push_back(p);}
    else if(t=="seg"){Seg s;f>>s.net>>s.layer>>s.w>>s.a.first>>s.a.second>>s.b.first>>s.b.second;fixedSeg.push_back(s);}
    else if(t=="fvia"){Via v;f>>v.net>>v.p.first>>v.p.second;fixedVia.push_back(v);}
    else if(t=="keep"){Rect r;f>>r.x0>>r.y0>>r.x1>>r.y1;keep.push_back(r);}
    else if(t=="novia"){Rect r;f>>r.x0>>r.y0>>r.x1>>r.y1;novia.push_back(r);}   // tracks may cross, vias may not
    else if(t=="circ"){Circ c;f>>c.x>>c.y>>c.r;circ.push_back(c);}
    else if(t=="region"){Region r;f>>r.cat>>r.layer>>r.r.x0>>r.r.y0>>r.r.x1>>r.r.y1>>r.mul;regions.push_back(r);}
    else if(t=="conn"){Conn c;string a,b;f>>c.net>>a>>b>>c.kind>>c.mask>>c.maxlen;c.a=padIx.at(a);c.b=b=="PLANE"?-1:padIx.at(b);conns.push_back(c);}
    else if(t=="apart"){Apart r;f>>r.dist>>r.cost; vector<int> g[2]; for(auto&v:g){int n;f>>n;v.resize(n);for(auto&q:v)f>>q;} for(int d=0;d<2;d++){Apart q=r;q.a.assign(nets.size(),0);q.b.assign(nets.size(),0);for(int n:g[d])q.a.at(n)=1;for(int n:g[1-d])q.b.at(n)=1;aparts.push_back(q);}}   // after the nets
    else if(t=="path"){Given g;int m;f>>g.net>>g.kind>>g.plane>>g.via.first>>g.via.second>>m;g.nodes.resize(m);for(auto&q:g.nodes)f>>q.first>>q.second.first>>q.second.second;given.push_back(g);}   // a path of an earlier run to start from: net, kind, 1 if it ends in a via to a plane, that via, nodes (layer x y)
    else {cerr<<"bad token "<<t<<"\n";return 2;}
  }
  auto T0=chrono::steady_clock::now(); (void)t0;
  buildStatic(); ocT.assign(K.size()*L,vector<uint16_t>(N,0)); ocV.assign(K.size(),vector<uint16_t>(N,0)); hist.assign(4,vector<float>(N,0));
  for(auto&r:aparts){ r.near.assign(L,vector<uint16_t>(N,0)); for(auto&s:fixedSeg)if(r.b[s.net]){ double d=r.dist; box(min(s.a.first,s.b.first)-d,min(s.a.second,s.b.second)-d,max(s.a.first,s.b.first)+d,max(s.a.second,s.b.second)+d,[&](int n){ if(segd(at(n),s.a,s.b)<d){ r.near[s.layer][n]++; if(s.layer)r.near[3-s.layer][n]++; } }); } }
  g.resize((size_t)N*L*9);ep.assign((size_t)N*L*9,0);par.resize((size_t)N*L*9);tgt.assign((size_t)N*L,0);
  int cats=0; for(auto&n:nets)cats=max(cats,n.cat+1); regmul.assign(cats,vector<vector<float>>(L));
  for(auto&r:regions){ for(int l=0;l<L;l++)if(r.layer<0||r.layer==l){ auto&m=regmul[r.cat][l]; if(m.empty())m.assign(N,1); box(r.r.x0,r.r.y0,r.r.x1,r.r.y1,[&](int n){m[n]=max(m[n],(float)r.mul);}); } }
  padNodes.resize(pads.size()); for(size_t i=0;i<pads.size();i++){auto&p=pads[i]; if(p.npth)continue; box(p.x0,p.y0,p.x1,p.y1,[&](int n){ if(!inpoly(at(n),p.poly))return; double d=1e9; for(size_t a=0,b=p.poly.size()-1;a<p.poly.size();b=a++)d=min(d,segd(at(n),p.poly[a],p.poly[b])); if(d<0.07)return; padNodes[i].push_back({0,n}); if(p.thru){padNodes[i].push_back({1,n});padNodes[i].push_back({2,n});} }); if(padNodes[i].empty())cerr<<"no grid node in pad "<<p.name<<"\n"; }
  // fixed copper: group touching segments, find the pads they touch
  fixComp.resize(nets.size()); { vector<int> comp(fixedSeg.size()); for(size_t i=0;i<comp.size();i++)comp[i]=i; bool ch=true;
    for(auto&v:fixedVia){ int c=-1; for(size_t i=0;i<comp.size();i++)if(fixedSeg[i].net==v.net&&segd(v.p,fixedSeg[i].a,fixedSeg[i].b)<1e-3){ if(c<0)c=comp[i]; else if(comp[i]!=c){int m=min(comp[i],c),M=max(comp[i],c); for(auto&q:comp)if(q==M)q=m; c=m;} } }   // a fixed via joins the layers
    while(ch){ch=false; for(size_t i=0;i<comp.size();i++)for(size_t j=0;j<i;j++)if(comp[i]!=comp[j]&&fixedSeg[i].net==fixedSeg[j].net&&fixedSeg[i].layer==fixedSeg[j].layer){auto&a=fixedSeg[i];auto&b=fixedSeg[j]; if(min(min(segd(a.a,b.a,b.b),segd(a.b,b.a,b.b)),min(segd(b.a,a.a,a.b),segd(b.b,a.a,a.b)))<1e-3){int m=min(comp[i],comp[j]),M=max(comp[i],comp[j]);for(auto&c:comp)if(c==M)c=m;ch=true;}}}
    map<int,pair<vector<int>,vector<pair<int,int>>>> mm; for(size_t i=0;i<comp.size();i++){auto&s=fixedSeg[i];auto&e=mm[comp[i]]; for(int pi:nets[s.net].pins)if((pads[pi].thru||s.layer==0)&&(inpoly(s.a,pads[pi].poly)||inpoly(s.b,pads[pi].poly)))e.first.push_back(pi); box(min(s.a.first,s.b.first),min(s.a.second,s.b.second),max(s.a.first,s.b.first),max(s.a.second,s.b.second),[&](int n){if(segd(at(n),s.a,s.b)<0.055)e.second.push_back({s.layer,n});}); }
    for(auto&v:fixedVia)for(size_t i=0;i<comp.size();i++)if(fixedSeg[i].net==v.net&&segd(v.p,fixedSeg[i].a,fixedSeg[i].b)<1e-3){ auto&e=mm[comp[i]]; box(v.p.first,v.p.second,v.p.first,v.p.second,[&](int n){ if(hypot(at(n).first-v.p.first,at(n).second-v.p.second)<0.075)for(int l=0;l<L;l++)e.second.push_back({l,n}); }); break; }
    // fixed copper that touches no pad (a trunk line) becomes a pin of its net, so that the net is joined to it; planes need no joining
    for(auto&e:mm){ int n=fixedSeg[e.first].net; if(e.second.first.empty()&&!nets[n].plane&&!e.second.second.empty()){ Pad p; p.net=n; p.thru=false; p.npth=false; p.x0=p.y0=1e9; p.x1=p.y1=-1e9; p.name="TRUNK"; for(auto&q:e.second.second){Pt z=at(q.second);p.x0=min(p.x0,z.first-.5);p.x1=max(p.x1,z.first+.5);p.y0=min(p.y0,z.second-.5);p.y1=max(p.y1,z.second+.5);} nets[n].pins.push_back(pads.size()); e.second.first.push_back(pads.size()); pads.push_back(p); padNodes.push_back({}); } }
    for(auto&e:mm)fixComp[fixedSeg[e.first].net].push_back(e.second); }
  vector<vector<Conn>> byNet(nets.size()); for(auto&c:conns)byNet[c.net].push_back(c);
  routed.resize(nets.size()); vector<int> order; for(size_t i=0;i<nets.size();i++)if((nets[i].pins.size()>1||nets[i].plane)&&!count(leaveNets.begin(),leaveNets.end(),(int)i))order.push_back(i);
  auto ext=[&](int i){double a=1e9,b=-1e9,c=1e9,d=-1e9;for(int p:nets[i].pins){a=min(a,pads[p].x0);b=max(b,pads[p].x1);c=min(c,pads[p].y0);d=max(d,pads[p].y1);}return nets[i].plane?-1.0:b-a+d-c;};
  sort(order.begin(),order.end(),[&](int a,int b){return ext(a)<ext(b);});
  vector<string> fails; vector<vector<string>> nf(nets.size()); vector<char> dirty(nets.size(),1); int bestc=1<<30; vector<vector<Path>> bestR; vector<string> bestF;
  // start from the given paths: only nets without one, or in conflict, are routed
  if(!given.empty()){ auto node=[&](Pt p){return nid((int)lround((p.first-X0)/G),(int)lround((p.second-Y0)/G));};
    for(auto&z:given){Path p;p.ok=true;p.kind=z.kind;p.viaPlane=z.plane?node(z.via):-1;for(auto&q:z.nodes)p.nodes.push_back({q.first,node(q.second)});routed[z.net].push_back(p);stampPath(z.net,p,1);dirty[z.net]=0;}
    auto shut=[&](int16_t o,int n){return o==-2||(o>=0&&o!=n);};          // fixed copper, pads and forbidden areas can be new since the earlier run
    for(int n:order)for(auto&p:routed[n]){ for(auto&q:p.nodes)if(shut(stT[p.kind*L+q.first][q.second],n))dirty[n]=1; if(p.viaPlane>=0&&shut(stV[p.kind][p.viaPlane],n))dirty[n]=1; for(size_t i=1;i<p.nodes.size();i++)if(p.nodes[i].first!=p.nodes[i-1].first&&shut(stV[p.kind][p.nodes[i].second],n))dirty[n]=1; }
    for(int n:order)if(!routed[n].empty()){ for(auto&p:routed[n])stampPath(n,p,-1); for(auto&p:routed[n]){for(auto&q:p.nodes)if(ocT[p.kind*L+q.first][q.second])dirty[n]=1;if(p.viaPlane>=0&&ocV[p.kind][p.viaPlane])dirty[n]=1;for(size_t i=1;i<p.nodes.size();i++)if(p.nodes[i].first!=p.nodes[i-1].first&&ocV[p.kind][p.nodes[i].second])dirty[n]=1;} for(auto&p:routed[n])stampPath(n,p,1); } }
  // Stuck: the lines in conflict have only ways through lines that are in no conflict themselves, and those are never moved. After STALL iterations without a better result
  // the price of a conflict falls and rises again, so that they go through, and the others have to move.
  const int STALL=6; int ramp=given.empty()?0:4,still=0;
  for(int it=0;it<iters;it++,ramp++){
    PRES=ramp==0?0.3:min(60.0,0.5*pow(1.35,ramp)); fails.clear();
    for(int net:order){ if(!dirty[net]&&(it>2||!given.empty()))continue; for(auto&p:routed[net])stampPath(net,p,-1); routed[net].clear(); nf[net].clear(); ownVias.clear(); for(auto&v:fixedVia)if(v.net==net)ownVias.push_back(v.p);
      auto&nt=nets[net]; map<int,int> uf; for(int p:nt.pins)uf[p]=p; auto find=[&](int a){while(uf[a]!=a)a=uf[a];return a;};
      map<int,vector<pair<int,int>>> cu; for(auto&fc:fixComp[net]) if(!fc.first.empty()){ for(int q:fc.first)uf[find(q)]=find(fc.first[0]); auto&v=cu[fc.first[0]]; v.insert(v.end(),fc.second.begin(),fc.second.end()); }
      auto addv=[&](const Path&p){ if(p.viaPlane>=0)ownVias.push_back(at(p.viaPlane)); for(size_t i=1;i<p.nodes.size();i++)if(p.nodes[i].first!=p.nodes[i-1].first)ownVias.push_back(at(p.nodes[i].second)); };
      auto bb=[&](const vector<pair<int,int>>&v){Rect r{1e9,1e9,-1e9,-1e9};for(auto&q:v){Pt a=at(q.second);r.x0=min(r.x0,a.first);r.x1=max(r.x1,a.first);r.y0=min(r.y0,a.second);r.y1=max(r.y1,a.second);}return r;};
      for(auto&c:byNet[net]){ Path p=search(net,c.kind,c.mask,padNodes[c.a],c.b<0?vector<pair<int,int>>():padNodes[c.b],c.b<0,c.maxlen,c.b<0?Rect{0,0,0,0}:bb(padNodes[c.b]));
        if(!p.ok){nf[net].push_back(nt.name+" "+pads[c.a].name+" - "+(c.b<0?"plane":pads[c.b].name));continue;} addv(p); routed[net].push_back(p); if(c.b>=0){uf[find(c.b)]=find(c.a);} auto&v=cu[c.a]; v.insert(v.end(),p.nodes.begin(),p.nodes.end()); if(p.viaPlane>=0)for(int l=0;l<L;l++)v.push_back({l,p.viaPlane}); }
      if(!nt.plane){ // join what is left: grow from the first component to the nearest other one
        while(true){ map<int,vector<int>> co; for(int p:nt.pins)co[find(p)].push_back(p); if(co.size()<2)break; 
          // start from the smallest component (usually one pin)
          auto s=co.begin(); for(auto i=co.begin();i!=co.end();++i)if(i->second.size()<s->second.size())s=i;
          vector<pair<int,int>> a,b; map<int,int> own; bool fine=false; for(int p:nt.pins){ bool in=find(p)==s->first; auto&v=in?a:b; v.insert(v.end(),padNodes[p].begin(),padNodes[p].end()); auto c=cu.find(p); if(c!=cu.end())v.insert(v.end(),c->second.begin(),c->second.end()); }
          for(int p:s->second)if(min(pads[p].x1-pads[p].x0,pads[p].y1-pads[p].y0)<0.45)fine=true;
          int k=nt.kind; if(fine&&K[k].w>0.31)for(size_t j=0;j<K.size();j++)if(fabs(K[j].w-0.3)<1e-6&&K[j].dom==K[k].dom&&fabs(K[j].clr-K[k].clr)<1e-6)k=j;
          Path p=search(net,k,7,a,b,false,0,bb(b)); if(!p.ok){nf[net].push_back(nt.name+" "+pads[s->second[0]].name+" - rest");uf[s->first]=find(co.begin()->first==s->first?next(co.begin())->first:co.begin()->first);continue;}
          addv(p); routed[net].push_back(p); auto&v=cu[s->second[0]]; v.insert(v.end(),p.nodes.begin(),p.nodes.end()); for(size_t i=1;i<p.nodes.size();i++)if(p.nodes[i].first!=p.nodes[i-1].first)for(int l=0;l<L;l++)v.push_back({l,p.nodes[i].second});
          // which component was reached
          int e=p.nodes.back().second,el=p.nodes.back().first,hit=-1; for(int q:nt.pins)if(find(q)!=s->first){ for(auto&z:padNodes[q])if(z.second==e&&z.first==el)hit=q; auto c=cu.find(q); if(hit<0&&c!=cu.end())for(auto&z:c->second)if(z.second==e&&z.first==el)hit=q; if(hit>=0)break; }
          if(hit<0){nf[net].push_back(nt.name+" lost target");break;} uf[s->first]=find(hit); } }
      for(auto&p:routed[net])stampPath(net,p,1); }
    // conflicts: each net against the others
    int nc=0; vector<char> bad(nets.size(),0); vector<string> who; for(int net:order){ for(auto&p:routed[net])stampPath(net,p,-1); int c=0; Pt w{0,0}; int wl=0; for(auto&p:routed[net]){ for(auto&q:p.nodes)if(ocT[p.kind*L+q.first][q.second]){c++;hist[q.first][q.second]+=0.4f;w=at(q.second);wl=q.first;} auto vc=[&](int v){if(ocV[p.kind][v]){c++;hist[3][v]+=0.8f;w=at(v);wl=9;}}; if(p.viaPlane>=0)vc(p.viaPlane); for(size_t i=1;i<p.nodes.size();i++)if(p.nodes[i].first!=p.nodes[i-1].first)vc(p.nodes[i].second);} for(auto&p:routed[net])stampPath(net,p,1); if(c){nc+=c;bad[net]=1;char b[200];snprintf(b,200,"%s(%d @%.1f,%.1f L%d)",nets[net].name.c_str(),c,w.first,w.second,wl);who.push_back(b);} }
    for(size_t i=0;i<nf.size();i++){for(auto&z:nf[i])fails.push_back(z);if(!nf[i].empty())bad[i]=1;} int score=nc+1000*fails.size(); if(score<bestc){bestc=score;bestR=routed;bestF=fails;still=0;} else if(PRES>=60&&++still>=STALL){ramp=2;still=0;}
    double el=chrono::duration<double>(chrono::steady_clock::now()-T0).count();
    fprintf(stderr,"it %d t %.0fs conflicts %d nets %zu fails %zu |",it,el,nc,who.size(),fails.size()); for(size_t i=0;i<who.size()&&i<6;i++)fprintf(stderr," %s",who[i].c_str()); for(size_t i=0;i<fails.size()&&i<6;i++)fprintf(stderr," no way: %s",fails[i].c_str()); fprintf(stderr,"\n");
    if(!nc&&(fails.empty()||it>20))break; dirty=bad; if(it%6==5)for(size_t i=0;i<nets.size();i++)if(rand()%100<15)dirty[i]=1;
  }
  routed=bestR; ofstream o(argv[2]); o<<"{\"conflicts\":"<<bestc<<",\"fails\":["; for(size_t i=0;i<bestF.size();i++)o<<(i?",":"")<<"\""<<bestF[i]<<"\""; o<<"],\"paths\":["; bool first=true; const char*LN[3]={"F.Cu","In2.Cu","B.Cu"};
  for(int net:order)for(auto&p:routed[net]){ o<<(first?"":",\n")<<"{\"net\":\""<<nets[net].name<<"\",\"w\":"<<K[p.kind].w<<",\"plane\":"; first=false; if(p.viaPlane>=0){Pt q=at(p.viaPlane);o<<"["<<q.first<<","<<q.second<<"]";}else o<<"null"; o<<",\"nodes\":["; for(size_t i=0;i<p.nodes.size();i++){Pt q=at(p.nodes[i].second);char b[80];snprintf(b,80,"%s[\"%s\",%.4f,%.4f]",i?",":"",LN[p.nodes[i].first],q.first,q.second);o<<b;} o<<"]}"; }
  o<<"],\n\"stitch\":["; // ground vias that tie the pours together: a legal spot near each point of a 5 mm grid
  { for(auto&v:ocT)fill(v.begin(),v.end(),0); for(auto&v:ocV)fill(v.begin(),v.end(),0); for(int net:order)for(auto&p:routed[net])stampPath(net,p,1);
    for(size_t ni=0;ni<nets.size();ni++)if(nets[ni].plane&&nets[ni].name.find("STITCH")!=string::npos){ int k=nets[ni].kind; ownVias.clear(); for(auto&v:fixedVia)if(v.net==(int)ni)ownVias.push_back(v.p);
      vector<Pt> have; for(auto&p:routed[ni])if(p.viaPlane>=0)have.push_back(at(p.viaPlane)); bool f1=true;
      // ground vias must also clear every other net: count copper of other nets only
      for(auto&p:routed[ni])stampPath(ni,p,-1);
      for(double y=Y0+2;y<Y1-1;y+=5)for(double x=X0+1;x<X1-1;x+=5){ if(!keep.empty()&&x<keep[0].x1+0.6)continue; int best=-1;double bd=2.0; box(x-2,y-2,x+2,y+2,[&](int n){ Pt q=at(n); double d=hypot(q.first-x,q.second-y); if(d>=bd||stV[k][n]!=-1&&stV[k][n]!=(int)ni||ocV[k][n])return; bool cl=true; for(auto&h:have)if(hypot(h.first-q.first,h.second-q.second)<1.5)cl=false; for(auto&h:ownVias)if(hypot(h.first-q.first,h.second-q.second)<1.0)cl=false; if(!cl)return; bool pc=true; for(int l=0;l<L;l++){int16_t o=stT[k*L+l][n]; if(o!=-1&&o!=(int)ni)pc=false; if(ocT[k*L+l][n])pc=false;} if(pc){bd=d;best=n;} });
        if(best>=0){have.push_back(at(best)); o<<(f1?"":",")<<"["<<at(best).first<<","<<at(best).second<<"]"; f1=false;} } } }
  o<<"]}\n"; return bestc?1:0; }
