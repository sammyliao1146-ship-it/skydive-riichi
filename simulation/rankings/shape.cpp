// Offline 13/14-tile shanten table. No game I/O or strategy decisions.
// For each suit, each possible tile count, meld count and pair flag, store
// min sum(max(0,target[i]-hand[i])) over all complete target shapes.
#include <algorithm>
#include <array>
#include <cstdint>
#include <vector>
using TableRow = std::array<unsigned char, 10>;
constexpr int POW5[] = {1,5,25,125,625,3125,15625,78125,390625,1953125};

struct Table {
    std::vector<TableRow> rows;
    int size;
    void seed(int index, int meld, int pair, int start) {
        rows[index][2*meld+pair] = 0;
        if (meld == 4) return;
        for (int i=start; i<size; ++i) {
            if (index/POW5[i]%5 <= 1)
                seed(index+3*POW5[i],meld+1,pair,i);
            if (size==9 && i<7 && index/POW5[i]%5<4 &&
                index/POW5[i+1]%5<4 && index/POW5[i+2]%5<4)
                seed(index+31*POW5[i],meld+1,pair,i);
        }
    }
    explicit Table(int n): rows(POW5[n]),size(n) {
        for (auto &r: rows) r.fill(32);
        seed(0,0,0,0);
        for (int i=0;i<n;i++) seed(2*POW5[i],0,1,0);
        // One extra tile costs nothing. A missing tile costs one.
        for (int axis=0;axis<n;axis++) {
            int step=POW5[axis];
            for (int block=0;block<POW5[n];block+=5*step) {
                for(int j=block+step;j<block+5*step;j++)
                    for (int k=0;k<10;k++)
                        rows[j][k]=std::min(rows[j][k], rows[j-step][k]);
                for(int j=block+4*step-1;j>=block;j--)
                    for (int k=0;k<10;k++)
                        rows[j][k]=std::min<int>(rows[j][k],rows[j+step][k]+1);
            }
        }
    }
};

static Table suit(9), honor(7);
static inline TableRow merge(const TableRow &a, const TableRow &b) {
    TableRow v;
    for(int n=0;n<=4;n++) {
        int no=32, pair=32;
        for(int i=0;i<=n;i++) {
            int j=n-i;
            no=std::min(no,a[2*i]+b[2*j]);
            pair=std::min(pair,std::min(a[2*i+1]+b[2*j],a[2*i]+b[2*j+1]));
        }
        v[2*n]=no;
        v[2*n+1]=pair;
    }
    return v;
}

struct Hand {
    int ids[4]={}, kinds=0, pairs=0, terminals=0, duplicate=0;
    int tiles[34]={};
    void change(int i,int d) {
        int old=tiles[i];
        int now=(tiles[i]+=d);
        ids[i/9]+=d*POW5[i%9];
        int single=(now>0)-(old>0), pair=(now>=2)-(old>=2);
        kinds+=single;
        pairs+=pair;
        if(i>=27 || i%9==0 || i%9==8) {
            terminals+=single;
            duplicate+=pair;
        }
    }
    int distance(int target) const {
        auto a=merge(suit.rows[ids[0]],suit.rows[ids[1]]);
        auto b=merge(suit.rows[ids[2]],honor.rows[ids[3]]);
        int best=target==9 ? std::min(6-pairs+std::max(0,7-kinds),13-terminals-(duplicate>0)) : 32;
        for(int i=0;i<=target;i++)
            best=std::min(best,a[i]+b[target-i]-1);
        return best;
    }
};

// Return current shanten and one row of shanten/ukeire masks per distinct discard.
// All fifth copies, including drawing the tile just discarded, are excluded by visible counts.
extern "C" int analyze14(const uint8_t* tiles,const uint8_t* known,int8_t* distance,uint64_t* effective) {
    Hand h;
    int total=0;
    for(int i=0;i<34;i++) {
        if(tiles[i]>known[i] || known[i]>4) return -2;
        for (int n=0;n<tiles[i];n++) h.change(i,1);
        total+=tiles[i];
    }
    if(total>14 || total%3!=2) return -2;
    const int target=2*(total/3)+1;
    int current=h.distance(target);
    for(int cut=0;cut<34;cut++) if(tiles[cut]) {
        h.change(cut,-1);
        int sh=h.distance(target);
        distance[cut]=sh;
        uint64_t mask=0;
        for(int draw=0;draw<34;draw++) if(known[draw]<4) {
            h.change(draw,1);
            if(h.distance(target)<sh) mask|=uint64_t(1)<<draw;
            h.change(draw,-1);
        }
        effective[cut]=mask;
        h.change(cut,1);
    }
    return current;
}
