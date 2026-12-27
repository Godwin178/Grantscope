"""Beat the slime mould: design a railway from where people live.

Recipe: start from the peaks' minimum spanning tree, then greedily add the
track (chords, hub links, coverage branches) that buys the most improvement
per kilometre in people within 1 km, trip directness and freedom from
cut-off bridges, against soft targets estimated from the city's population
and density. Between rounds, bend existing track sideways toward uncovered
people, relocate free nodes, and prune track whose loss per kilometre is
smallest. Three spending levels are tried and the shortest network that
meets the targets (with penalties for shortfalls) is kept.
"""
import json, sys, math
sys.setrecursionlimit(100000)
import numpy as np
from scipy.spatial import Delaunay, cKDTree
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra, minimum_spanning_tree
from scipy.spatial.distance import cdist


def bridges(n, links):
    adj=[[] for _ in range(n)]
    for i,(a,b) in enumerate(links):
        adj[a].append((b,i)); adj[b].append((a,i))
    disc=[-1]*n; low=[0]*n; t=[0]; br=set()
    def dfs(u,pe):
        disc[u]=low[u]=t[0]; t[0]+=1
        for v,ei in adj[u]:
            if ei==pe: continue
            if disc[v]==-1:
                dfs(v,ei); low[u]=min(low[u],low[v])
                if low[v]>disc[u]: br.add(ei)
            else:
                low[u]=min(low[u],disc[v])
    for s0 in range(n):
        if disc[s0]==-1 and adj[s0]: dfs(s0,-1)
    return br

def sigmoid(x): return 1/(1+math.exp(-max(-30,min(30,x))))

def select_hubs(X, peaks, extra=100, radius=1.6, spacing=1.1):
    tree=cKDTree(X[:,:2])
    neigh=tree.query_ball_point(X[:,:2],radius)
    rows=np.concatenate([np.full(len(v),i) for i,v in enumerate(neigh)])
    cols=np.concatenate([np.asarray(v,int) for v in neigh])
    S=csr_matrix((np.ones(len(rows)),(rows,cols)),shape=(len(X),len(X)))
    cover=np.zeros(len(X),bool)
    for p in peaks: cover[tree.query_ball_point(p,radius)]=True
    hubs=[list(p) for p in peaks]
    dmin=np.min(cdist(X[:,:2],np.array(peaks)),axis=1)
    pop=X[:,2]
    for _ in range(extra):
        gains=S@(pop*(~cover)); gains[dmin<spacing]=-1
        ci=int(np.argmax(gains))
        if gains[ci]<=0: break
        hubs.append([X[ci,0],X[ci,1]]); cover[neigh[ci]]=True
        dmin=np.minimum(dmin,np.hypot(X[:,0]-X[ci,0],X[:,1]-X[ci,1]))
    return np.array(hubs,float)

class Solver:
    def __init__(self, people, peaks, extra=100, lam0=0.0022, lam_mult=1.0, pt_shift=0.0):
        self.X=np.array(people,float); self.pop=self.X[:,2]; self.tot=self.pop.sum()
        self.peaks=np.array(peaks,float); self.npeak=len(peaks)
        self.tree=cKDTree(self.X[:,:2])
        nodes=select_hubs(self.X,self.peaks,extra)
        self.nodes=[list(p) for p in nodes]
        # density feature: share of pop in cells denser than 2500/km2 (cell area from grid spacing)
        self.dshare=float(self.pop[self.pop>2000].sum()/self.tot)
        popM=self.tot/1e6
        self.lam=lam0*lam_mult*((4.5/min(max(popM,0.5),10.0))**0.9)*((0.66/max(self.dshare,0.15))**1.2)
        self.Pt=min(0.80,0.42+0.43*self.dshare+0.02*math.log2(max(popM,0.5)/4.5)+pt_shift)
        self.Dt=1.34
        self.Ct=max(0.012,0.13-0.12*self.dshare)
        # candidate edges
        cand=set(); n0=len(self.nodes); N=np.array(self.nodes)
        D=cdist(N,N)
        for a in range(n0):
            for b in range(a+1,n0):
                if D[a,b]<=14.0 or (a<self.npeak and b<self.npeak and D[a,b]<=32):
                    cand.add((a,b))
        for t in Delaunay(N).simplices:
            for a,b in ((t[0],t[1]),(t[1],t[2]),(t[0],t[2])): cand.add((min(int(a),int(b)),max(int(a),int(b))))
        self.edges=[]; self.alive=[]; self.cells=[]; self.L=[]
        self.cnt=np.zeros(len(self.X),int)
        for a,b in sorted(cand): self._new_edge(a,b,alive=False)
        self.pool=list(range(len(self.edges)))
        M=minimum_spanning_tree(cdist(self.peaks,self.peaks)).tocoo()
        eidx={e:i for i,e in enumerate(self.edges)}
        for a,b in zip(M.row,M.col):
            e=(min(int(a),int(b)),max(int(a),int(b)))
            if e in eidx: self.add(eidx[e])
            else:
                i=self._new_edge(e[0],e[1],alive=False); self.add(i)
    def seg_cells(self,A,B):
        A=np.array(A,float); B=np.array(B,float); ab=B-A; l=np.hypot(*ab)
        mid=(A+B)/2
        idx=np.array(self.tree.query_ball_point(mid,l/2+1.05),int)
        if len(idx)==0: return idx
        t=np.clip(((self.X[idx,:2]-A)@ab)/max(ab@ab,1e-9),0,1)
        proj=A+np.outer(t,ab)
        return idx[np.hypot(self.X[idx,0]-proj[:,0],self.X[idx,1]-proj[:,1])<=1.0]
    def _new_edge(self,a,b,alive=False):
        self.edges.append((a,b)); self.alive.append(alive)
        self.L.append(float(np.hypot(self.nodes[a][0]-self.nodes[b][0],self.nodes[a][1]-self.nodes[b][1])))
        self.cells.append(self.seg_cells(self.nodes[a],self.nodes[b]))
        return len(self.edges)-1
    def add(self,i):
        if not self.alive[i]: self.alive[i]=True; self.cnt[self.cells[i]]+=1
    def remove(self,i):
        if self.alive[i]: self.alive[i]=False; self.cnt[self.cells[i]]-=1
    def weights(self,st):
        wp=1.3*sigmoid((self.Pt-st['people'])/0.03)+0.05
        wd=1.3*sigmoid((st['detour']-self.Dt)/0.05)+0.03
        wc=1.3*sigmoid((st['cutoff']-self.Ct)/0.02)+0.03
        return wp,wd,wc
    def loss(self,st):
        # barrier loss (lower better)
        def sp(x): return math.log1p(math.exp(max(-30,min(30,x))))
        return (1.3*0.03*sp((self.Pt-st['people'])/0.03)
               +1.3*0.05*sp((st['detour']-self.Dt)/0.05)
               +1.3*0.02*sp((st['cutoff']-self.Ct)/0.02))
    def state(self):
        all_idxs=[i for i,a in enumerate(self.alive) if a]
        adj={}
        for i in all_idxs:
            a,b=self.edges[i]; adj.setdefault(a,[]).append(b); adj.setdefault(b,[]).append(a)
        main={0}; stack=[0]
        while stack:
            u=stack.pop()
            for v in adj.get(u,[]):
                if v not in main: main.add(v); stack.append(v)
        idxs=[i for i in all_idxs if self.edges[i][0] in main and self.edges[i][1] in main]
        self.main_nodes=main
        self.cnt_main=np.zeros(len(self.X),int)
        for i in idxs: self.cnt_main[self.cells[i]]+=1
        el=[self.edges[i] for i in idxs]; ll=np.array([self.L[i] for i in idxs])
        n=len(self.nodes)
        r=[a for a,b in el]+[b for a,b in el]; c=[b for a,b in el]+[a for a,b in el]
        G=csr_matrix((np.r_[ll,ll],(r,c)),shape=(n,n))
        D=dijkstra(G,indices=list(range(self.npeak)))
        Dp=D[:,:self.npeak]; E=cdist(self.peaks,self.peaks); iu=np.triu_indices(self.npeak,1)
        det=float(np.mean(Dp[iu]/E[iu])) if np.isfinite(Dp[iu]).all() else 9.9
        pn=float(self.pop[self.cnt_main>0].sum()/self.tot)
        low,br,comp,par,depth,below=self.bridge_info(el,ll)
        return dict(len=float(ll.sum()),people=pn,detour=det,cutoff=low/max(ll.sum(),1e-9),lowkm=low,
                    D=D,idxs=idxs,el=el,ll=ll,bridges=br,comp=comp,par=par,depth=depth,below=below,E=E,iu=iu)
    def bridge_info(self,el,ll):
        n=len(self.nodes); br=bridges(n,el)
        parent=list(range(n))
        def find(x):
            while parent[x]!=x: parent[x]=parent[parent[x]]; x=parent[x]
            return x
        for k,(a,b) in enumerate(el):
            if k not in br:
                ra,rb=find(a),find(b)
                if ra!=rb: parent[ra]=rb
        comp=np.array([find(i) for i in range(n)])
        held={}
        for a in range(self.npeak): held[comp[a]]=held.get(comp[a],0)+1
        adj={}
        for k in br:
            a,b=el[k]; ra,rb=comp[a],comp[b]
            adj.setdefault(ra,[]).append((rb,ll[k])); adj.setdefault(rb,[]).append((ra,ll[k]))
        par={}; depth={}; order=[]
        for root in list(adj.keys()):
            if root in par: continue
            par[root]=None; depth[root]=0; stack=[root]
            while stack:
                u=stack.pop(); order.append(u)
                for v,l in adj.get(u,[]):
                    if v not in par: par[v]=(u,l); depth[v]=depth[u]+1; stack.append(v)
        below={u:held.get(u,0) for u in order}; low=0.0
        for u in reversed(order):
            if par.get(u):
                p,l=par[u]; below[p]+=below[u]
                if 0<below[u]<self.npeak: low+=l
        return low,br,comp,par,depth,below
    def path_bridge_km(self,st,a,b):
        ca,cb=st['comp'][a],st['comp'][b]
        if ca==cb: return 0.0
        par,depth,below=st['par'],st['depth'],st['below']
        if ca not in par or cb not in par: return 0.0
        def root(x):
            while par.get(x): x=par[x][0]
            return x
        if root(ca)!=root(cb): return 0.0
        km=0.0; x,y=ca,cb
        while depth[x]>depth[y]:
            p,l=par[x]
            if 0<below[x]<self.npeak: km+=l
            x=p
        while depth[y]>depth[x]:
            p,l=par[y]
            if 0<below[y]<self.npeak: km+=l
            y=p
        while x!=y:
            p,l=par[x]
            if 0<below[x]<self.npeak: km+=l
            x=p; p,l=par[y]
            if 0<below[y]<self.npeak: km+=l
            y=p
        return km
    def grow(self, max_add=260):
        st=self.state(); st_main=self.main_nodes
        for step in range(max_add):
            wp,wd,wc=self.weights(st); st_main=self.main_nodes
            cand=[i for i in self.pool if not self.alive[i] and (self.edges[i][0] in st_main or self.edges[i][1] in st_main)]
            if not cand: break
            uncovered=self.cnt_main==0
            pgain=np.array([self.pop[c[uncovered[c]]].sum()/self.tot if len(c) else 0.0 for c in (self.cells[i] for i in cand)])
            A=np.array([self.edges[i][0] for i in cand]); B=np.array([self.edges[i][1] for i in cand])
            ll=np.array([self.L[i] for i in cand])
            D=st['D']
            # approx detour potential: shortcut for endpoint pair + people
            approx=(wp*pgain)/(ll+2.0)
            # add detour approx for peak-connected endpoints: max(0,D[a,b]-l) scaled
            Dab=np.array([D[a,b] if a<self.npeak else np.inf for a,b in zip(A,B)])
            # D rows are peaks; D[a,b] valid if a peak. For hub a, use min over peaks? skip
            approx=approx+wd*np.where(np.isfinite(Dab),np.maximum(0,Dab-ll),0)*0.002/(ll+2.0)
            top=np.argsort(-approx)[:300]
            # exact dgain for top
            Dp=D[:,:self.npeak]; base=Dp[st['iu']]
            best=None
            cand_t=[cand[t] for t in top]
            for s in range(0,len(cand_t),150):
                chunk=cand_t[s:s+150]
                a=np.array([self.edges[i][0] for i in chunk]); b=np.array([self.edges[i][1] for i in chunk])
                l=np.array([self.L[i] for i in chunk])
                via=np.minimum(D[:,a].T[:,:,None]+l[:,None,None]+D[:,b].T[:,None,:],
                               D[:,b].T[:,:,None]+l[:,None,None]+D[:,a].T[:,None,:])
                new=np.minimum(Dp[None],via)
                dg=np.mean((base[None]-new[:,st['iu'][0],st['iu'][1]])/st['E'][st['iu']],axis=1)
                dg=np.where(np.isfinite(dg),dg,0)
                for j,i in enumerate(chunk):
                    t=top[s+j]; aa,bb=self.edges[i]
                    debridge=self.path_bridge_km(st,aa,bb)
                    cut_new=(st['lowkm']-debridge)/(st['len']+self.L[i])
                    benefit=wp*pgain[t]+wd*dg[j]+wc*(st['cutoff']-cut_new)
                    ratio=benefit/(self.L[i]+2.0)
                    if best is None or ratio>best[0]: best=(ratio,i)
            if best is None or best[0]<self.lam: break
            self.add(best[1]); st=self.state()
        return st
    def branches(self, max_add=60):
        st=self.state()
        # sparse radius matrix for uncovered density
        neigh=self.tree.query_ball_point(self.X[:,:2],1.3)
        rows=np.concatenate([np.full(len(v),i) for i,v in enumerate(neigh)])
        cols=np.concatenate([np.asarray(v,int) for v in neigh])
        S=csr_matrix((np.ones(len(rows)),(rows,cols)),shape=(len(self.X),len(self.X)))
        for step in range(max_add):
            wp,wd,wc=self.weights(st)
            if wp<0.15: break
            uncovered=self.cnt_main==0
            gains=S@(self.pop*uncovered)
            order=np.argsort(-gains)[:400]
            endpoints=[]; 
            for ci in order:
                if gains[ci]<=0: break
                p=self.X[ci,:2]
                if all(np.hypot(p[0]-q[0],p[1]-q[1])>1.6 for q in endpoints):
                    endpoints.append(p)
                if len(endpoints)>=50: break
            alive_nodes=sorted({x for i in st['idxs'] for x in self.edges[i]})
            N=np.array([self.nodes[i] for i in alive_nodes])
            best=None
            for p in endpoints:
                d=np.hypot(N[:,0]-p[0],N[:,1]-p[1])
                for k in np.argsort(d)[:6]:
                    if d[k]>10 or d[k]<0.4: continue
                    node=alive_nodes[k]; A=np.array(self.nodes[node],float)
                    for ext in (0.0,0.45):
                        B=p+(p-A)*ext
                        if np.max(np.abs(B))>30: continue
                        cells=self.seg_cells(A,B)
                        gain=self.pop[cells[uncovered[cells]]].sum()/self.tot if len(cells) else 0
                        l=np.hypot(*(B-A)); ratio=wp*gain/(l+1.0)
                        if best is None or ratio>best[0]: best=(ratio,node,B,gain,l)
            if best is None or best[0]<self.lam: break
            _,node,B,gain,l=best
            self.nodes.append([float(B[0]),float(B[1])])
            i=self._new_edge(node,len(self.nodes)-1,alive=False); self.add(i)
            st=self.state()
        return st
    def bends(self, max_add=60):
        st=self.state()
        for step in range(max_add):
            wp,wd,wc=self.weights(st)
            if wp<0.15: break
            uncovered=self.cnt_main==0
            # usage weight per alive edge
            D=st['D']; Dp=D[:,:self.npeak]
            el=st['el']; ll=st['ll']
            A=np.array([a for a,b in el]); B=np.array([b for a,b in el])
            via=np.minimum(D[:,A].T[:,:,None]+ll[:,None,None]+D[:,B].T[:,None,:],
                           D[:,B].T[:,:,None]+ll[:,None,None]+D[:,A].T[:,None,:])
            tight=(np.abs(via-Dp[None])<1e-6)
            usage=(tight[:,st['iu'][0],st['iu'][1]]/st['E'][st['iu']]).sum(1)/len(st['iu'][0])
            # shortlist edges by uncovered pop near midpoint
            cand=[]
            for k,i in enumerate(st['idxs']):
                if ll[k]<1.7: continue
                a,b=el[k]; mid=(np.array(self.nodes[a])+np.array(self.nodes[b]))/2
                idx=self.tree.query_ball_point(mid,ll[k]/2+1.6)
                up=self.pop[idx][uncovered[idx]].sum()/self.tot if idx else 0
                cand.append((up,k))
            cand.sort(reverse=True)
            best=None
            for up,k in cand[:35]:
                if up<0.002: break
                i=st['idxs'][k]; a,b=el[k]
                PA=np.array(self.nodes[a],float); PB=np.array(self.nodes[b],float); ab=PB-PA; l=np.hypot(*ab)
                perp=np.array([-ab[1],ab[0]])/l
                for t in (0.3,0.5,0.7):
                    for off in (-1.6,-1.1,-0.7,-0.4,0.4,0.7,1.1,1.6):
                        M=PA+ab*t+perp*off
                        if np.max(np.abs(M))>30: continue
                        cells=np.union1d(self.seg_cells(PA,M),self.seg_cells(M,PB))
                        gain=self.pop[cells[uncovered[cells]]].sum()/self.tot if len(cells) else 0
                        extra=np.hypot(*(M-PA))+np.hypot(*(PB-M))-l
                        if extra<0.01: continue
                        det_loss=usage[k]*extra
                        ratio=(wp*gain-wd*det_loss)/extra
                        if best is None or ratio>best[0]: best=(ratio,i,M,gain,extra)
            if best is None or best[0]<self.lam: break
            _,i,M,gain,extra=best
            a,b=self.edges[i]; self.remove(i)
            self.nodes.append([float(M[0]),float(M[1])]); mid=len(self.nodes)-1
            self.add(self._new_edge(a,mid,alive=False)); self.add(self._new_edge(mid,b,alive=False))
            st=self.state()
        return st

    def relocate(self, max_rounds=3):
        for _ in range(max_rounds):
            st=self.state(); wp,wd,wc=self.weights(st)
            uncovered=self.cnt_main==0
            incident={}
            for i in st['idxs']:
                a,b=self.edges[i]; incident.setdefault(a,[]).append(i); incident.setdefault(b,[]).append(i)
            moved=0
            for node,inc in list(incident.items()):
                if node<self.npeak: continue
                P=np.array(self.nodes[node],float)
                # candidate positions: ring + uncovered centroid nearby
                cands=[]
                for r in (0.35,0.7):
                    for ang in np.linspace(0,2*np.pi,8,endpoint=False):
                        cands.append(P+r*np.array([np.cos(ang),np.sin(ang)]))
                idx=self.tree.query_ball_point(P,2.2)
                if idx:
                    w=self.pop[idx]*uncovered[idx]
                    if w.sum()>0: cands.append((self.X[idx,:2]*w[:,None]).sum(0)/w.sum())
                # current incident cells coverage counts excluding incident edges
                base_cnt=self.cnt_main.copy()
                for i in inc: base_cnt[self.cells[i]]-=1
                cur_len=sum(self.L[i] for i in inc)
                cur_cov=set()
                for i in inc: cur_cov.update(self.cells[i].tolist())
                cur_people=sum(self.pop[c] for c in cur_cov if base_cnt[c]==0)/self.tot
                best=None
                for Q in cands:
                    if np.max(np.abs(Q))>30: continue
                    new_len=0; new_cov=set()
                    for i in inc:
                        a,b=self.edges[i]; other=b if a==node else a
                        O=np.array(self.nodes[other],float)
                        new_len+=np.hypot(*(Q-O))
                        new_cov.update(self.seg_cells(Q,O).tolist())
                    new_people=sum(self.pop[c] for c in new_cov if base_cnt[c]==0)/self.tot
                    # objective: benefit - lam*len change (detour approx ignored, small moves)
                    obj=wp*(new_people-cur_people)-self.lam*(new_len-cur_len)
                    if best is None or obj>best[0]: best=(obj,Q)
                if best and best[0]>0.0004:
                    self.nodes[node]=[float(best[1][0]),float(best[1][1])]
                    for i in inc:
                        a,b=self.edges[i]
                        self.L[i]=float(np.hypot(self.nodes[a][0]-self.nodes[b][0],self.nodes[a][1]-self.nodes[b][1]))
                        self.cells[i]=self.seg_cells(self.nodes[a],self.nodes[b])
                    moved+=1
                    st=self.state(); uncovered=self.cnt_main==0
            if moved==0: break
        return self.state()
    def prune(self, max_remove=80):
        st=self.state()
        for step in range(max_remove):
            # approx loss per edge
            uncovered_uniq=[]
            for i in st['idxs']:
                c=self.cells[i]
                uncovered_uniq.append(self.pop[c[self.cnt_main[c]==1]].sum()/self.tot if len(c) else 0)
            wp,wd,wc=self.weights(st)
            approx=np.array(uncovered_uniq)*wp/np.maximum(st['ll'],0.05)
            order=np.argsort(approx)[:18]
            best=None
            base_loss=self.loss(st)
            for k in order:
                i=st['idxs'][k]
                self.remove(i); m=self.state()
                if m['detour']>9: 
                    self.add(i); continue
                ratio=(self.loss(m)-base_loss)/max(st['len']-m['len'],1e-9)
                self.add(i)
                if best is None or ratio<best[0]: best=(ratio,i)
            if best is None or best[0]>self.lam*0.5: break
            self.remove(best[1]); st=self.state()
        return st
    def solve(self, rounds=3):
        st=self.grow()
        for r in range(rounds):
            st=self.branches(); st=self.bends(); st=self.relocate(); st=self.prune(); st=self.grow()
        return st
    def output(self):
        # keep only nodes in peak component; remap
        st=self.state()
        # component of peak0 via alive edges
        adj={}
        for i in st['idxs']:
            a,b=self.edges[i]; adj.setdefault(a,[]).append(b); adj.setdefault(b,[]).append(a)
        seen={0}; stack=[0]
        while stack:
            u=stack.pop()
            for v in adj.get(u,[]):
                if v not in seen: seen.add(v); stack.append(v)
        nodes=sorted(seen); remap={old:new for new,old in enumerate(nodes)}
        # peaks must be present; if a peak isolated (shouldn't), add it
        for p in range(self.npeak):
            if p not in remap:
                remap[p]=len(nodes); nodes.append(p)
        links=[[remap[a],remap[b]] for i in st['idxs'] for a,b in [self.edges[i]] if a in seen and b in seen]
        return [self.nodes[i] for i in nodes], links, [remap[p] for p in range(self.npeak)]

def main():
    city=json.load(open(sys.argv[1]))
    best=None
    for lam_mult,pt_shift in [(1.0,0.0),(0.75,0.02),(1.35,-0.015)]:
        cand=Solver(city["people"],city["peaks"],extra=120,lam0=0.0020,lam_mult=lam_mult,pt_shift=pt_shift)
        cst=cand.solve()
        key=(cst["len"]+1800*max(0,cand.Pt-cst["people"])
             +1000*max(0,cst["detour"]-cand.Dt)+600*max(0,cst["cutoff"]-cand.Ct))
        if best is None or key<best[0]: best=(key,cand)
    nodes,links,peaks_out=best[1].output()
    json.dump({"nodes":[[float(x),float(y)] for x,y in nodes],
               "links":[[int(a),int(b)] for a,b in links],
               "peaks":[int(p) for p in peaks_out]},open(sys.argv[2],"w"))

if __name__=="__main__":
    main()
