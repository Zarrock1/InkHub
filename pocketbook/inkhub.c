#include <inkview.h>
#include <curl/curl.h>
#include <stdatomic.h>

#define DIR FLASHDIR "/InkHub/"
#define MAX 500
#define LIMIT 2000000
typedef struct {
    int id, pos, rev, fav;
    char title[801];
} Article;

static Article list[MAX];
static int count, selected, page, favorites, w, h, row, rows, size = 32;
static char *body, base[256], token[80], url[1024];
static int length, next, turns;
static int history[2048], depth, conflict;
static ifont *font;
static atomic_int state;
static pthread_t worker;

static FILE *itemfile(int id, const char *suffix, const char *mode) {
    char path[128];
    snprintf(path, sizeof path, DIR "%d.%s", id, suffix);
    return fopen(path, mode);
}

static int save(const char *path, const char *data, size_t n) {
    char tmp[256];
    snprintf(tmp, sizeof tmp, "%s.tmp", path);
    FILE *f = fopen(tmp, "wb");
    if (!f) return 0;
    int ok = fwrite(data, 1, n, f) == n;
    return fclose(f) == 0 && ok && rename(tmp, path) == 0;
}

static void mark(Article *a, int dirty) {
    char path[128], data[96];
    snprintf(path, sizeof path, DIR "%d.pos", a->id);
    snprintf(data, sizeof data, "%d %d %d %d", a->pos, a->rev, a->fav, dirty);
    save(path, data, strlen(data));
}

static int restore(Article *a) {
    FILE *f = itemfile(a->id, "pos", "r");
    if (!f) return 0;
    int pos, rev, fav, dirty;
    int ok = fscanf(f, "%d%d%d%d", &pos, &rev, &fav, &dirty) == 4;
    fclose(f);
    if (!ok || pos < 0 || rev < a->rev) return 0;
    a->pos = pos;
    a->rev = rev;
    a->fav = fav;
    return dirty;
}

static int parse(FILE *f, Article *a) {
    char line[1024];
    if (!fgets(line, sizeof line, f)) return 0;
    return sscanf(line, "%d\t%d\t%d\t%d\t%800[^\n]", &a->id, &a->pos, &a->rev,
                  &a->fav, a->title) == 5 && a->id > 0 && a->pos>=0;
}

static void load(void) {
    FILE *f = fopen(DIR "library", "r");
    count = selected = page = 0;
    if (!f) return;
    Article a;
    while (count < MAX && parse(f, &a)) {
        restore(&a);
        if (!favorites || a.fav) list[count++] = a;
    }
    fclose(f);
}

typedef struct { char *data; size_t len; } Buffer;
static size_t receive(char *data, size_t size, size_t n, void *arg) {
    Buffer *b = arg;
    n *= size;
    if (n > LIMIT - b->len) return 0;
    memcpy(b->data + b->len, data, n);
    b->len += n;
    b->data[b->len] = 0;
    return n;
}

static int request(const char *path, const char *post, Buffer *b) {
    CURL *c = curl_easy_init();
    if (!c) return 0;
    char address[512], auth[128];
    snprintf(address, sizeof address, "%s%s", base, path);
    snprintf(auth, sizeof auth, "Authorization: Bearer %s", token);
    struct curl_slist *headers = curl_slist_append(NULL, auth);
    if (post) headers = curl_slist_append(headers, "Content-Type: application/json");
    b->len = 0;
    curl_easy_setopt(c, CURLOPT_URL, address);
    curl_easy_setopt(c, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(c, CURLOPT_PROTOCOLS, (long)CURLPROTO_HTTPS);
    curl_easy_setopt(c, CURLOPT_SSL_VERIFYPEER, 1L);
    curl_easy_setopt(c, CURLOPT_SSL_VERIFYHOST, 2L);
    curl_easy_setopt(c, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(c, CURLOPT_TIMEOUT, 35L);
    curl_easy_setopt(c, CURLOPT_CONNECTTIMEOUT, 8L);
    curl_easy_setopt(c, CURLOPT_WRITEFUNCTION, receive);
    curl_easy_setopt(c, CURLOPT_WRITEDATA, b);
    if (post) curl_easy_setopt(c, CURLOPT_POSTFIELDS, post);
    long code = 0;
    if (curl_easy_perform(c) == CURLE_OK) curl_easy_getinfo(c, CURLINFO_RESPONSE_CODE, &code);
    curl_slist_free_all(headers);
    curl_easy_cleanup(c);
    return code == 200 || code == 201 ? 1 : code == 409 ? -1 : 0;
}

static int sync_all(Buffer *b) {
    char path[160];
    if (*url) {
        char json[1100];
        if (strpbrk(url, "\"\\\r\n")) return 0;
        snprintf(json, sizeof json, "{\"url\":\"%s\"}", url);
        if (request("/articles", json, b)!=1) return 0;
    }
    FILE *f = fopen(DIR "library", "r");
    Article a;
    while (f && parse(f, &a)) {
        if (!restore(&a)) continue;
        snprintf(path, sizeof path, "/progress/%d?offset=%d&revision=%d&favorite=%d",
                 a.id, a.pos, a.rev, a.fav);
        int result=request(path, "", b);
        if (!result) {
            fclose(f);
            return 0;
        }
        if (result<0) {
            conflict=1;
            mark(&a,0);
            continue;
        }
        a.rev++;
        mark(&a, 0);
    }
    if (f) fclose(f);
    if (request("/library", NULL, b)!=1 || !save(DIR "incoming", b->data, b->len)) return 0;
    f = fopen(DIR "incoming", "r");
    if (!f) return 0;
    while (parse(f, &a)) {
        FILE *cached = itemfile(a.id, "txt", "r");
        if (cached) {
            fclose(cached);
            continue;
        }
        snprintf(path, sizeof path, "/articles/%d", a.id);
        if (request(path, NULL, b)!=1) {
            fclose(f);
            return 0;
        }
        snprintf(path, sizeof path, DIR "%d.txt", a.id);
        if (!save(path, b->data, b->len)) {
            fclose(f);
            return 0;
        }
    }
    fclose(f);
    return rename(DIR "incoming", DIR "library") == 0;
}

static void *download(void *arg) {
    Buffer b = {malloc(LIMIT + 1), 0};
    int ok = b.data && sync_all(&b);
    free(b.data);
    state = ok ? 2 : 3;
    return NULL;
}

static void draw(void) {
    ClearScreen();
    SetFont(font, BLACK);
    if (body) {
        Article *a = &list[selected];
        char *end = DrawTextRect(24, 20, w-48, h-row-40, body+a->pos, ALIGN_LEFT|VALIGN_TOP);
        next = end && end > body+a->pos && end <= body+length ? end-body : length;
        char status[96];
        snprintf(status, sizeof status, "%s %d%%", a->fav ? "★" : "☆", 100*a->pos/length);
        const char *actions[]={status,"−","+","Назад"};
        for (int i=0;i<4;i++)
            DrawTextRect(i*w/4,h-row,w/4,row,actions[i],ALIGN_CENTER|VALIGN_MIDDLE);
    } else {
        const char *title = state == 1 ? "Синхронизация…" : state == 3 ? "Ошибка синхронизации • Повторить" :
                            conflict ? "Позиция обновлена с сервера" :
                            favorites ? "Избранное" : "InkHub • Библиотека";
        DrawTextRect(0,0,w,row,title,ALIGN_CENTER|VALIGN_MIDDLE);
        if (count>rows) {
            DrawString(12,row/4,"‹");
            DrawString(w-36,row/4,"›");
        }
        for (int i=0; i<rows && page+i<count; i++) {
            Article *a=&list[page+i];
            int y=(i+1)*row;
            DrawTextRect(20,y,w-40,row,a->title,ALIGN_LEFT|VALIGN_MIDDLE|DOTS);
            if (page+i == selected) DrawRect(4,y,w-8,row,BLACK);
        }
        const char *actions[]={"Обновить","URL","★","Выход"};
        for (int i=0;i<4;i++)
            DrawTextRect(i*w/4,h-row,w/4,row,actions[i],ALIGN_CENTER|VALIGN_MIDDLE);
    }
    if (turns++ % 10 == 0) FullUpdate();
    else PartialUpdate(0,0,w,h);
}

static void poll(void) {
    if (state == 1) {
        SetHardTimer("InkHub",poll,400);
        return;
    }
    pthread_join(worker,NULL);
    if (state==2) state=0;
    load();
    draw();
}

static int connected(int status) {
    if (status<0 || pthread_create(&worker,NULL,download,NULL)) state=3;
    else SetHardTimer("InkHub",poll,400);
    draw();
    return 0;
}

static void start(char *input) {
    if (!input || !*input) return;
    conflict=0;
    state=1;
    draw();
    if (GetNetState()==CONNECTED) connected(NET_OK);
    else if (NetConnectAsync(connected)<0) {
        state=3;
        draw();
    }
}

static void open_article(void) {
    if (selected>=count) return;
    FILE *f=itemfile(list[selected].id,"txt","rb");
    if (!f) return;
    body=malloc(LIMIT+1);
    length=body ? fread(body,1,LIMIT,f) : 0;
    fclose(f);
    if (!length) {
        free(body);
        body=NULL;
        return;
    }
    body[length]=0;
    depth=0;
    if (list[selected].pos>=length || (body[list[selected].pos]&192)==128) list[selected].pos=0;
}

static void turn(int direction) {
    Article *a=&list[selected];
    if (direction>0 && next<length) {
        if (depth==2048) {
            memmove(history,history+1,2047*sizeof(int));
            depth--;
        }
        history[depth++]=a->pos;
        a->pos=next;
    } else if (direction<0 && depth) {
        a->pos=history[--depth];
    } else if (direction<0 && a->pos) {
        int p=a->pos;
        char saved=body[p];
        body[p]=0;
        int start=p>8192 ? p-8192 : 0;
        while ((body[start]&192)==128) start++;
        int right=p;
        while (start<right) {
            int mid=(start+right)/2;
            while (mid>start && (body[mid]&192)==128) mid--;
            if (TextRectHeight(w-48,body+mid,ALIGN_LEFT)>h-row-40) {
                start=mid+1;
                while ((body[start]&192)==128) start++;
            } else right=mid;
        }
        body[p]=saved;
        a->pos=start;
    }
    mark(a,1);
}

static void layout(void) {
    w=ScreenWidth();
    h=ScreenHeight();
    row=h/12;
    rows=h/row-2;
    if (font) CloseFont(font);
    font=OpenFont("LiberationSans",size,1);
    if (!font) font=GetThemeFont("menu.font","LiberationSans,32");
    page=selected/rows*rows;
}

static int handler(int event, int x, int y) {
    if (event==EVT_INIT) {
        mkdir(DIR,0700);
        curl_global_init(CURL_GLOBAL_DEFAULT);
        FILE *f=fopen(DIR "config","r");
        if (f) {
            if (fscanf(f,"%255s%79s",base,token)!=2 || strncmp(base,"https://",8) ||
                strpbrk(base+8,"/?#@") || strlen(token)!=64) *base=0;
            fclose(f);
        }
        f=fopen(DIR "size","r");
        if (f) {
            if (fscanf(f,"%d",&size)!=1 || size<18 || size>54) size=32;
            fclose(f);
        }
        load();
        layout();
    }
    if (event==EVT_SHOW || event==EVT_ORIENTATION) {
        layout();
        draw();
    }
    if (state==1 || state==2 || (event!=EVT_POINTERUP && event!=EVT_KEYPRESS)) return 0;
    int touch=event==EVT_POINTERUP, zone=touch ? x*4/w : -1;
    int back=!touch && (x==IV_KEY_BACK || x==IV_KEY_HOME);
    int direction=touch ? (x<w/2 ? -1 : 1) :
        (x==IV_KEY_PREV || x==IV_KEY_UP || x==IV_KEY_LEFT ? -1 :
         x==IV_KEY_NEXT || x==IV_KEY_DOWN || x==IV_KEY_RIGHT ? 1 : 0);
    if (body) {
        if (back || (touch && y>=h-row && zone==3)) {
            free(body);
            body=NULL;
            load();
        } else if (touch && y>=h-row) {
            if (zone==0) {
                list[selected].fav^=1;
                mark(&list[selected],1);
            } else {
                size+=zone==1 ? -2 : 2;
                if (size<18) size=18;
                if (size>54) size=54;
                char value[8];
                snprintf(value,sizeof value,"%d",size);
                save(DIR "size",value,strlen(value));
                depth=0;
                layout();
            }
        } else if (direction) turn(direction);
    } else if (back || (touch && y>=h-row && zone==3)) CloseApp();
    else if (touch && y>=h-row && zone==2) {
        favorites^=1;
        conflict=0;
        load();
    } else if ((touch && y>=h-row) || (!touch && x==IV_KEY_MENU)) {
        if (!*base) Message(ICON_WARNING,"InkHub","Создайте InkHub/config",3000);
        else if (zone==1) {
            *url=0;
            OpenKeyboard("HTTPS",url,sizeof url-1,KBD_URL,start);
        } else {
            *url=0;
            start("sync");
        }
    } else if (touch && y<row && count>rows) {
        int pages=(count+rows-1)/rows;
        page=((page/rows+(x<w/2 ? pages-1 : 1))%pages)*rows;
        selected=page;
    } else if (touch && y>=row && y<(rows+1)*row) {
        int index=page+y/row-1;
        if (index<count) {
            selected=index;
            open_article();
        }
    } else if (!touch && x==IV_KEY_OK) open_article();
    else if (!touch && direction && count) {
        selected=(selected+count+direction)%count;
        page=selected/rows*rows;
    }
    draw();
    return 0;
}

int main(void) {
    InkViewMain(handler);
    return 0;
}
