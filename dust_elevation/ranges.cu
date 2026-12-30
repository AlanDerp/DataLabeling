#define K extern "C" __global__ void
#define ID int i=blockIdx.x*blockDim.x+threadIdx.x
#define S 32768
#define P 73728
typedef unsigned long long U;
K localFrame(const float4 *p,float4 *o,int n){
 ID;if(i>=n)return;float4 a=p[i];if(a.w<0){o[i]=make_float4(20,20,0,-1);return;}
 o[i]=make_float4(-.00822584f*a.x+.99996617f*a.y,.67552788f*a.x+.00555697f*a.y+.7373135f*a.z,.73728856f*a.x+.00606502f*a.y-.67555074f*a.z+2.201824f,a.w);
}
K transform(const float4 *p,const float *t,float4 *o,int n){
 ID;if(i>=n)return;float4 a=p[i];
 o[i]=make_float4(t[0]*a.x+t[1]*a.y+t[2]*a.z+t[3],t[4]*a.x+t[5]*a.y+t[6]*a.z+t[7],t[8]*a.x+t[9]*a.y+t[10]*a.z+t[11],a.w);
}
__device__ float range(float4 a){return sqrtf(a.x*a.x+a.y*a.y+a.z*a.z);}
K project(const float4 *p,U *win,int *idx,int n){
 ID;if(i>=n)return;float4 a=p[i];float r=range(a);
 float yaw=atan2f(a.y,a.z)*57.295779513f,pitch=atan2f(a.x,hypotf(a.y,a.z))*57.295779513f;
 int ix=-1;
 if(a.w>=0&&a.z>0&&yaw>=-60&&yaw<=60&&pitch>=-54&&pitch<=16){
 int x=min(383,max(0,int((yaw+60.f)/120.f*384.f))),y=min(191,max(0,int((1.f-(pitch+54.f)/70.f)*192.f)));
 ix=y*384+x;atomicMin(win+ix,(U(__float_as_uint(r))<<32)|U(i));}
 idx[i]=ix;
}
K image(const float4 *p,const U *win,const float *norm,float *out){
 ID;if(i>=P)return;int j=(int)win[i];float4 a=j<0?make_float4(0,0,0,0):p[j];float z[]={range(a),a.x,a.y,a.z,a.w};
 #pragma unroll
 for(int s=0;s<5;s++)out[s*P+i]=j<0?0:(z[s]-norm[s])/norm[5+s];
}
__device__ int key(int u,int v,int w){return ((u*73856093u)^(v*19349663u)^(w*83492791u))&524287;}
__device__ int c(float a){return __float2int_rd(a*(1.f/.06f));}
K bucket(const float4 *p,int *head,int *link,int n){
 ID;if(i>=n)return;float4 a=p[i];if(a.w<0)return;link[i]=atomicExch(head+key(c(a.x),c(a.y),c(a.z)),i);
}
__device__ float dd(float4 a,float4 b){float x=a.x-b.x,y=a.y-b.y,z=a.z-b.z;return x*x+y*y+z*z;}
K lift(const float4 *p,const int *head,const int *link,const int *px,const U *win,const float *prob,float *out,int n,int stats){
 ID;if(i>=n)return;
 float4 a=p[i];if(a.w<0){out[5*i]=-1;for(int k=1;k<5;k++)out[5*i+k]=0;return;}int j=px[i];bool own=j>=0&&int(win[j])==i;
 float R=.08f+.015f*range(a),best=1e6f,b=best,d=best;
 int u=-1,v=-1,w=-1,n1=0,n2=0,n3=0;
 // Search successive shells. Once the third nearest winner is closer
 // than the unvisited-cell lower bound, no outer shell can change the vote.
 int X=c(a.x),Y=c(a.y),Z=c(a.z);
 float rem=fminf(fminf(a.x-X*.06f,(X+1)*.06f-a.x),fminf(fminf(a.y-Y*.06f,(Y+1)*.06f-a.y),fminf(a.z-Z*.06f,(Z+1)*.06f-a.z)));
 for(int rad=0;rad<=int(R/.06f)+1;rad++){
 if(own&&!stats)break;
 for(int z=Z-rad;z<=Z+rad;z++)for(int y=Y-rad;y<=Y+rad;y++)for(int x=X-rad;x<=X+rad;x++){
 if(max(abs(x-X),max(abs(y-Y),abs(z-Z)))!=rad)continue;
 float dx=fmaxf(0.f,fabsf(a.x-(x+.5f)*.06f)-.030001f),dy=fmaxf(0.f,fabsf(a.y-(y+.5f)*.06f)-.030001f),dz=fmaxf(0.f,fabsf(a.z-(z+.5f)*.06f)-.030001f);
 if(dx*dx+dy*dy+dz*dz>fmaxf(stats?.003601f:0.f,fminf(d,R*R)))continue;
 for(int h=head[key(x,y,z)];h>=0;h=link[h]){
 float4 m=p[h];float l=dd(a,m);if(l>R*R||h==i)continue;
 if(c(m.x)!=x||c(m.y)!=y||c(m.z)!=z)continue;
 if(stats){n1+=l<=.000225f;n2+=l<=.0009f;n3+=l<=.0036f;}
 if(own||l>d)continue;
 int k=px[h];if(k<0||int(win[k])!=h)continue;
 if(l<best||(l==best&&k<u)){w=v;d=b;v=u;b=best;u=k;best=l;}
 else if(l<b||(l==b&&k<v)){w=v;d=b;v=k;b=l;}
 else if(l<d||(l==d&&k<w)){w=k;d=l;}
 }}
 float edge=fmaxf(0.f,rem+rad*.06f-1.e-6f);
 if((!stats||rad>=1)&&(own||edge*edge>=fminf(d,R*R)))break;
 }
 if(own){best=0;u=j;w=v=-1;}
 float sum=0,ds=0;int ids[]={u,v,w};float D[]={best,b,d};
 #pragma unroll
 for(int h=0;h<3;h++)if(ids[h]>=0){float q=1.f/fmaxf(D[h],.000025f);int ix=ids[h];ds+=q*prob[2*P+ix];sum+=q*(prob[2*P+ix]+prob[P+ix]);}
 out[5*i]=u>=0?ds/fmaxf(sum,1.e-16f):-1.f;
 out[5*i+1]=n1;out[5*i+2]=n2;out[5*i+3]=n3;out[5*i+4]=sqrtf(best);
}
K perCell(const long long *idx,const bool *dust,int *head,int *link,int n){
 ID;if(i>=n||dust[i]||idx[i]>=S||idx[i]<0)return;link[i]=atomicExch(head+idx[i],i);
}
K elevation(const float4 *q,const int *head,const int *link,float *h,int *count){
 ID;if(i>=S)return;
 int n=0;float lo=1e10f,hi=-1e10f;
 for(int j=head[i];j>=0;j=link[j]){float z=q[j].z;lo=fminf(lo,z);hi=fmaxf(hi,z);n++;}
 count[i]=n;
 if(!n){h[i]=h[i+S]=h[i+2*S]=__int_as_float(0x7fc00000);return;}
 h[i+S]=hi;h[i+2*S]=lo;
 // Upper median selected from actual returns; no interpolation across cells.
 int k=n/2;
 while(hi>lo){
 float mid=lo+(hi-lo)*.5f;if(mid>=hi)mid=lo;
 int cnt=0;float left=lo,right=hi;
 for(int j=head[i];j>=0;j=link[j]){float z=q[j].z;if(z<=mid){left=fmaxf(z,left);cnt++;}else right=fminf(z,right);}
 if(cnt>k)hi=left;else lo=right;
 }
 h[i]=lo;
}
K cells(const float4*q,const long long *index,int*head,int*link,int n){
 ID;if(i>=n||index[i]>=S)return;link[i]=atomicExch(head+index[i],i);
}
K summarize(const float4*q,const int*head,const int*link,const float*f,float*out,int prev){
 ID;if(i>=S)return;
 float a=1e5f,b=-1e5f,high=0,t=0;double s=0,ss=0,sum=0,prob=0;int n=0;
 for(int j=head[i];j>=0;j=link[j]){
 float4 v=q[j];float z=v.z;
 a=fminf(a,z);b=fmaxf(b,z);s+=z;ss+=double(z)*z;sum+=v.w;n++;
 if(!prev){float p=fmaxf(0.f,f[j*5]);prob+=p;high=fmaxf(high,p);t+=p>=.5f;}
 }
 float *o=out+16*i+(prev?10:0);
 if(!n)return;
 double base=0,cnt=0;
 for(int j=head[i];j>=0;j=link[j])if(q[j].z<=a+.04f){base+=q[j].z;cnt++;}
 base/=cnt;o[0]=base;o[1]=log1pf(n)*.25f;o[2]=fminf(4.f,(b-a)*5.f);o[3]=fminf(4.f,(s/n-base)*8.f);
 if(!prev){o[4]=sqrtf(fmaxf(0.f,(ss-s*s/n)/n))*5.f;o[5]=sum*20.f/n;o[6]=prob/n;o[7]=high;o[8]=t/n;o[9]=cnt/n;}
 else if(out[i*16+1]>0){o[4]=fminf(4.f,fmaxf(-4.f,(out[i*16]-base)*10.f));o[5]=1;}
}
K build_points(const float4*q,const long long *idx,const float*f,const float*bev,float*out,int n){
 ID;if(i>=n)return;
 float4 a=q[i];float v=f[i*5],p=fmaxf(v,0.f);const float *b=bev+idx[i]*16;
 float *o=out+16*i;
 o[0]=p;o[1]=v<0;o[2]=.2f*logf((p+.0001f)/(1.0001f-p));
 o[3]=log1pf(f[i*5+1])*.4f;o[4]=log1pf(f[i*5+2])*.32f;o[5]=log1pf(f[i*5+3])*.25f;
 o[6]=fminf(2.f,f[i*5+4]*25.f);o[7]=a.w*16.f;o[8]=a.z;
 o[9]=fminf(4.f,(a.z-b[0])*10.f);o[10]=b[11]?fminf(4.f,fmaxf(-4.f,(a.z-b[10])*10.f)):0.f;
 o[11]=b[1];o[12]=b[2];o[13]=b[6];o[14]=b[8];o[15]=b[15];
}
