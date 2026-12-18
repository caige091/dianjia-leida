package com.chargetime.app;

import android.Manifest;
import android.app.Activity;
import android.app.TimePickerDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.graphics.drawable.ColorDrawable;
import android.text.TextUtils;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.net.Uri;
import android.os.Bundle;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.*;
import org.json.*;
import java.nio.charset.StandardCharsets;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.*;

public class MainActivity extends Activity implements LocationListener {
    private static final int GREEN = Color.rgb(119,240,201), INK = Color.rgb(244,247,250), MUTED = Color.rgb(170,182,196);
    private static final int CANVAS = Color.rgb(13,18,27), LINE = Color.rgb(47,61,76), TEAL_PALE = Color.rgb(18,52,48), WHITE = Color.rgb(25,33,46);
    private static final int ACCENT = Color.rgb(194,249,97), TIME_SURFACE = Color.rgb(16,34,52);
    private LinearLayout root, rows; private TextView summary, locationLabel, timeLabel; private Button locationButton, cityButton, priceSortButton, distanceSortButton, distanceFilterButton; private ScrollView listScroll;
    private String selectedCity="南通";
    private EditText search; private JSONArray stations = new JSONArray();
    private int minute; private Location position; private LocationManager manager;
    private boolean sortByDistance=false;
    private boolean priceDescending=false, distanceDescending=false;
    private boolean priceSortChosen=false, distanceSortChosen=false;
    private int distanceLimit=0;
    private double[] converted;
    private final Handler locationHandler = new Handler(Looper.getMainLooper());
    private final Runnable expireLocation = () -> {
        if(position!=null && ageMillis(position)>=LOCATION_MAX_AGE_MS){
            position=null;converted=null;
            locationLabel.setText("位置已过期，正在获取实时位置…");renderPreservingScroll();
        }
    };
    private static final long LOCATION_MAX_AGE_MS = 120000;
    private static final float LOCATION_MAX_ERROR_METERS = 200f;

    public void onCreate(Bundle state) { super.onCreate(state); getWindow().setStatusBarColor(CANVAS); getWindow().setNavigationBarColor(CANVAS);
        Calendar c=Calendar.getInstance(TimeZone.getTimeZone("Asia/Shanghai")); c.add(Calendar.MINUTE,30); minute=c.get(Calendar.HOUR_OF_DAY)*60+c.get(Calendar.MINUTE);
        manager=(LocationManager)getSystemService(LOCATION_SERVICE);
        try (InputStream in=getAssets().open("stations.json"); ByteArrayOutputStream out=new ByteArrayOutputStream()) {
            byte[] buf=new byte[8192]; int n; while((n=in.read(buf))!=-1)out.write(buf,0,n);
            stations=new JSONObject(new String(out.toByteArray(),StandardCharsets.UTF_8)).getJSONArray("stations");
        } catch(Exception e){ Toast.makeText(this,"无法读取站点数据",Toast.LENGTH_LONG).show(); }
        build(); render();
    }
    private int dp(float v){return (int)(v*getResources().getDisplayMetrics().density+.5f);}
    private TextView text(String value,int size,int color){TextView t=new TextView(this);t.setText(value);t.setTextSize(size);t.setTextColor(color);t.setIncludeFontPadding(false);return t;}
    private GradientDrawable shape(int color,int radius,int stroke){GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(dp(radius));if(stroke!=0)d.setStroke(dp(1),stroke);return d;}
    private RippleDrawable touchShape(int color,int radius,int stroke){return new RippleDrawable(ColorStateList.valueOf(0x4477F0C9),shape(color,radius,stroke),null);}
    private Button button(String label){Button b=new Button(this);b.setText(label);b.setAllCaps(false);b.setTextColor(GREEN);b.setTextSize(13);b.setMinHeight(dp(40));b.setMinimumHeight(0);b.setPadding(dp(12),0,dp(12),0);b.setBackground(touchShape(TEAL_PALE,12,0));return b;}
    private void updateSortButton(Button button,String label,boolean active){button.setText(label);button.setTextColor(active?ACCENT:INK);button.setBackground(touchShape(active?TEAL_PALE:WHITE,11,active?0:LINE));}
    private class RadarPanel extends LinearLayout {
        private final Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);
        RadarPanel(){super(MainActivity.this);setWillNotDraw(false);setBackground(shape(TIME_SURFACE,16,Color.rgb(35,79,98)));}
        @Override protected void onDraw(Canvas canvas){
            super.onDraw(canvas);
            float cx=getWidth()-dp(64),cy=getHeight()/2f;
            paint.setStyle(Paint.Style.STROKE);paint.setStrokeWidth(dp(1));paint.setColor(Color.rgb(34,96,91));
            canvas.drawCircle(cx,cy,dp(25),paint);canvas.drawCircle(cx,cy,dp(43),paint);
            paint.setColor(Color.rgb(72,180,150));canvas.drawLine(cx,cy,cx+dp(30),cy-dp(30),paint);
            paint.setStyle(Paint.Style.FILL);paint.setColor(GREEN);canvas.drawCircle(cx,cy,dp(3),paint);
        }
    }
    private LinearLayout.LayoutParams margin(int w,int h,int top,int bottom){LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(w,h);p.topMargin=dp(top);p.bottomMargin=dp(bottom);return p;}
    private void build(){
        root=new LinearLayout(this);root.setOrientation(LinearLayout.VERTICAL);root.setBackgroundColor(CANVAS);root.setPadding(dp(16),dp(12),dp(16),0);setContentView(root);
        LinearLayout header=new LinearLayout(this);header.setGravity(Gravity.CENTER_VERTICAL);root.addView(header,margin(-1,dp(34),0,6));
        ImageView mark=new ImageView(this);
        mark.setImageResource(R.mipmap.ic_launcher);
        header.addView(mark,new LinearLayout.LayoutParams(dp(34),dp(34)));
        TextView title=text("电价雷达",21,INK);title.setTypeface(Typeface.DEFAULT,Typeface.BOLD);LinearLayout.LayoutParams tp=new LinearLayout.LayoutParams(0,-2,1);tp.leftMargin=dp(9);header.addView(title,tp);
        cityButton=button(selectedCity+" ▾");cityButton.setTextSize(12);cityButton.setPadding(dp(8),0,dp(8),0);cityButton.setMinHeight(dp(32));cityButton.setBackground(touchShape(TEAL_PALE,10,0));cityButton.setContentDescription("选择城市");header.addView(cityButton);cityButton.setOnClickListener(v->showCityPicker());
        LinearLayout controls=new RadarPanel();controls.setGravity(Gravity.CENTER_VERTICAL);controls.setPadding(dp(16),dp(12),dp(10),dp(12));root.addView(controls,margin(-1,dp(86),8,8));
        LinearLayout timeBox=new LinearLayout(this);timeBox.setOrientation(LinearLayout.VERTICAL);controls.addView(timeBox,new LinearLayout.LayoutParams(0,-2,1));
        timeBox.addView(text("预计到站 · 参考电价",11,MUTED));timeLabel=text("",19,INK);timeLabel.setTypeface(Typeface.DEFAULT,Typeface.BOLD);timeBox.addView(timeLabel,margin(-2,-2,7,0));
        Button time=button("修改时间");time.setTextColor(GREEN);time.setBackground(touchShape(Color.rgb(23,57,67),11,0)); controls.addView(time,new LinearLayout.LayoutParams(dp(84),dp(38))); time.setOnClickListener(v->new TimePickerDialog(this,(picker,h,m)->{minute=h*60+m;render();},minute/60,minute%60,true).show());
        LinearLayout locationRow=new LinearLayout(this);locationRow.setGravity(Gravity.CENTER_VERTICAL);root.addView(locationRow,margin(-1,dp(38),0,5));
        TextView pin=text("◉",15,GREEN);locationRow.addView(pin);locationLabel=text("点击定位，查看附近充电站",12,MUTED);LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(0,-2,1);lp.leftMargin=dp(7);locationRow.addView(locationLabel,lp);locationButton=button("定位");locationButton.setTextSize(12);locationButton.setBackgroundColor(Color.TRANSPARENT);locationRow.addView(locationButton,new LinearLayout.LayoutParams(dp(76),dp(38)));locationButton.setOnClickListener(v->locate());
        search=new EditText(this);search.setSingleLine(true);search.setTextSize(14);search.setTextColor(INK);search.setHintTextColor(Color.rgb(150,163,170));search.setHint("⌕   搜索站名、地址或运营商");search.setPadding(dp(14),0,dp(14),0);search.setBackground(shape(WHITE,13,LINE));root.addView(search,margin(-1,dp(44),0,8));
        search.addTextChangedListener(new TextWatcher(){public void beforeTextChanged(CharSequence s,int a,int c,int f){} public void onTextChanged(CharSequence s,int a,int b,int c){render();} public void afterTextChanged(Editable e){} });
        LinearLayout sortRow=new LinearLayout(this);sortRow.setGravity(Gravity.CENTER_VERTICAL);root.addView(sortRow);
        priceSortButton=button("价格排序 ▾");distanceSortButton=button("距离排序 ▾");distanceFilterButton=button("不限距离 ▾");
        Button[] sorts={priceSortButton,distanceSortButton,distanceFilterButton};for(int i=0;i<sorts.length;i++){Button b=sorts[i];b.setTextColor(INK);b.setTextSize(12);b.setPadding(0,0,0,0);b.setBackground(touchShape(WHITE,11,LINE));LinearLayout.LayoutParams sp=new LinearLayout.LayoutParams(0,dp(38),1);if(i>0)sp.leftMargin=dp(7);sortRow.addView(b,sp);}
        priceSortButton.setOnClickListener(v->showPriceSort());distanceSortButton.setOnClickListener(v->showDistanceSort());distanceFilterButton.setOnClickListener(v->showDistanceFilter());
        LinearLayout filterRow=new LinearLayout(this);filterRow.setGravity(Gravity.CENTER_VERTICAL);root.addView(filterRow,margin(-1,dp(43),3,0));
        summary=text("",11,MUTED);summary.setMaxLines(2);filterRow.addView(summary,new LinearLayout.LayoutParams(0,-2,1));
        listScroll=new ScrollView(this);listScroll.setClipToPadding(false);listScroll.setFillViewport(false);root.addView(listScroll,new LinearLayout.LayoutParams(-1,0,1));rows=new LinearLayout(this);rows.setOrientation(LinearLayout.VERTICAL);rows.setPadding(0,0,0,dp(16));listScroll.addView(rows);
    }
    private interface ChoiceAction { void select(int which); }
    private void showCityPicker(){
        String[][] cities={{"南通","nantong","nt"}};
        LinearLayout panel=sheetPanel();panel.addView(sheetTitle("选择城市"),margin(-1,-2,0,10));
        EditText query=new EditText(this);query.setSingleLine(true);query.setTextSize(14);query.setTextColor(INK);query.setHintTextColor(Color.rgb(150,163,170));query.setHint("搜索城市名或拼音首字母，如 NT");query.setPadding(dp(14),0,dp(14),0);query.setBackground(shape(CANVAS,13,LINE));panel.addView(query,margin(-1,dp(44),0,8));
        LinearLayout results=new LinearLayout(this);results.setOrientation(LinearLayout.VERTICAL);panel.addView(sheetScroll(results),new LinearLayout.LayoutParams(-1,-2));final android.app.Dialog[] dialogRef=new android.app.Dialog[1];
        Runnable update=()->{results.removeAllViews();String q=query.getText().toString().trim().toLowerCase(Locale.ROOT);int count=0;for(String[] city:cities){if(!q.isEmpty()&&!city[0].contains(q)&&!city[1].contains(q)&&!city[2].contains(q))continue;count++;LinearLayout row=new LinearLayout(this);row.setGravity(Gravity.CENTER_VERTICAL);row.setPadding(dp(14),0,dp(14),0);row.setBackground(touchShape(city[0].equals(selectedCity)?TEAL_PALE:WHITE,12,0));TextView name=text(city[0],15,city[0].equals(selectedCity)?GREEN:INK);if(city[0].equals(selectedCity))name.setTypeface(Typeface.DEFAULT,Typeface.BOLD);row.addView(name,new LinearLayout.LayoutParams(0,-2,1));TextView initials=text(city[2].toUpperCase(Locale.ROOT),12,MUTED);row.addView(initials);row.setContentDescription(city[0]+"，拼音首字母 "+city[2].toUpperCase(Locale.ROOT));row.setClickable(true);row.setFocusable(true);row.setOnClickListener(v->{selectedCity=city[0];cityButton.setText(selectedCity+" ▾");dialogRef[0].dismiss();});results.addView(row,margin(-1,dp(48),2,2));}if(count==0){TextView empty=text("没有找到匹配城市",13,MUTED);empty.setGravity(Gravity.CENTER);results.addView(empty,margin(-1,dp(56),2,2));}};
        query.addTextChangedListener(new TextWatcher(){public void beforeTextChanged(CharSequence s,int start,int count,int after){}public void onTextChanged(CharSequence s,int start,int before,int count){update.run();}public void afterTextChanged(Editable e){}});
        Button cancel=button("取消");cancel.setTextColor(MUTED);cancel.setBackground(touchShape(CANVAS,12,0));panel.addView(cancel,margin(-1,dp(44),8,0));
        dialogRef[0]=bottomSheet(panel);cancel.setOnClickListener(v->dialogRef[0].dismiss());update.run();
    }
    private void showChoice(String title,String[] items,int selected,ChoiceAction action){
        android.app.Dialog dialog=new android.app.Dialog(this);
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout panel=new LinearLayout(this);panel.setOrientation(LinearLayout.VERTICAL);panel.setPadding(dp(20),dp(20),dp(20),dp(16));panel.setBackground(shape(WHITE,22,0));
        TextView heading=text(title,19,INK);heading.setTypeface(Typeface.DEFAULT,Typeface.BOLD);panel.addView(heading,margin(-1,-2,0,10));
        for(int i=0;i<items.length;i++){
            final int index=i;boolean active=i==selected;
            LinearLayout option=new LinearLayout(this);option.setGravity(Gravity.CENTER_VERTICAL);option.setPadding(dp(14),0,dp(14),0);option.setBackground(touchShape(active?TEAL_PALE:WHITE,12,0));
            TextView label=text(items[i],15,active?GREEN:INK);if(active)label.setTypeface(Typeface.DEFAULT,Typeface.BOLD);option.addView(label,new LinearLayout.LayoutParams(0,-2,1));
            TextView check=text(active?"✓":"",17,GREEN);check.setTypeface(Typeface.DEFAULT,Typeface.BOLD);option.addView(check);
            option.setContentDescription(items[i]+(active?"，已选择":""));option.setClickable(true);option.setFocusable(true);option.setOnClickListener(v->{dialog.dismiss();action.select(index);});
            panel.addView(option,margin(-1,dp(48),2,2));
        }
        Button cancel=button("取消");cancel.setTextColor(MUTED);cancel.setBackground(touchShape(CANVAS,12,0));panel.addView(cancel,margin(-1,dp(46),10,0));cancel.setOnClickListener(v->dialog.dismiss());
        dialog.setContentView(panel);Window window=dialog.getWindow();if(window!=null){window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));window.setGravity(Gravity.BOTTOM);window.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);WindowManager.LayoutParams attrs=window.getAttributes();attrs.dimAmount=.35f;window.setAttributes(attrs);}
        dialog.show();if(window!=null)window.setLayout(WindowManager.LayoutParams.MATCH_PARENT,WindowManager.LayoutParams.WRAP_CONTENT);
    }
    private void showPriceSort(){
        showChoice("价格排序",new String[]{"价格由低到高","价格由高到低"},sortByDistance?-1:priceDescending?1:0,which->{sortByDistance=false;priceDescending=which==1;priceSortChosen=true;render();});
    }
    private void showDistanceSort(){
        showChoice("距离排序",new String[]{"距离由近到远","距离由远到近"},sortByDistance?(distanceDescending?1:0):-1,which->{sortByDistance=true;distanceDescending=which==1;distanceSortChosen=true;render();if(converted==null)locate();});
    }
    private void showDistanceFilter(){
        final int[] limits={1000,3000,5000,10000,0};
        int selected=4;for(int i=0;i<limits.length;i++)if(limits[i]==distanceLimit)selected=i;
        showChoice("距离设置",new String[]{"1 km 内","3 km 内","5 km 内","10 km 内","不限制距离"},selected,which->{distanceLimit=limits[which];render();if(distanceLimit>0 && converted==null)locate();});
    }
    private void locate(){
        if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)!=PackageManager.PERMISSION_GRANTED && checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)!=PackageManager.PERMISSION_GRANTED){requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION,Manifest.permission.ACCESS_COARSE_LOCATION},20);return;}
        position=null;converted=null;locationLabel.setText("正在获取实时位置…");renderPreservingScroll();
        boolean fine=checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED;
        boolean enabled=false, requested=false;
        for(String provider:new String[]{LocationManager.GPS_PROVIDER,LocationManager.NETWORK_PROVIDER}){
            if(!manager.isProviderEnabled(provider))continue;
            enabled=true;
            if(!fine && LocationManager.GPS_PROVIDER.equals(provider))continue;
            try{
                Location l=manager.getLastKnownLocation(provider);if(l!=null)onLocationChanged(l);
                manager.requestLocationUpdates(provider,3000,10,this);requested=true;
            }catch(SecurityException ignored){ /* Continue with other available providers. */ }
        }
        if(!enabled){locationLabel.setText("请开启手机定位服务");startActivity(new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS));}
        else if(!requested){locationLabel.setText("请在应用权限中开启精确定位");}
        else if(!fine && position==null && !locationLabel.getText().toString().contains("模拟")){
            locationLabel.setText("仅有模糊定位权限，请开启精确定位");
        }
    }
    public void onRequestPermissionsResult(int request,String[] permissions,int[] grants){super.onRequestPermissionsResult(request,permissions,grants);if(request==20){if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED||checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)==PackageManager.PERMISSION_GRANTED)locate();else locationLabel.setText("定位权限未开启，可继续查看价格");}}
    private boolean isMockLocation(Location location){return Build.VERSION.SDK_INT>=31?location.isMock():location.isFromMockProvider();}
    private long ageMillis(Location location){
        long time=location.getElapsedRealtimeNanos();
        if(time<=0)return Long.MAX_VALUE;
        return Math.max(0,(SystemClock.elapsedRealtimeNanos()-time)/1000000L);
    }
    public void onLocationChanged(Location l){
        if(l==null)return;
        if(isMockLocation(l)){
            position=null;converted=null;
            locationLabel.setText("检测到模拟位置，请关闭模拟定位后重试");renderPreservingScroll();return;
        }
        if(ageMillis(l)>LOCATION_MAX_AGE_MS){
            if(position==null){locationLabel.setText("位置已过期，正在获取实时位置…");}
            return;
        }
        if(!l.hasAccuracy() || l.getAccuracy()>LOCATION_MAX_ERROR_METERS){
            if(position==null)locationLabel.setText(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED?"定位精度不足，请移至开阔处等待":"仅有模糊定位权限，请开启精确定位");
            return;
        }
        // Avoid replacing a recent accurate fix with a less accurate provider update.
        if(position!=null && ageMillis(position)<30000 && l.getAccuracy()>position.getAccuracy())return;
        position=l;converted=gcj(l.getLatitude(),l.getLongitude());
        locationHandler.removeCallbacks(expireLocation);
        locationHandler.postDelayed(expireLocation,Math.max(1,LOCATION_MAX_AGE_MS-ageMillis(l)));
        locationLabel.setText("已定位 · 误差约 "+Math.round(l.getAccuracy())+" 米 · 直线距离");renderPreservingScroll();
    }
    public void onProviderDisabled(String p){} public void onProviderEnabled(String p){} public void onStatusChanged(String p,int s,Bundle b){}
    protected void onDestroy(){super.onDestroy();locationHandler.removeCallbacks(expireLocation);try{manager.removeUpdates(this);}catch(Exception ignored){}}
    private int parse(String s){try{return Integer.parseInt(s.substring(0,2))*60+Integer.parseInt(s.substring(3,5));}catch(Exception e){return -1;}}
    private android.app.Dialog bottomSheet(LinearLayout content){
        android.app.Dialog dialog=new android.app.Dialog(this);dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);dialog.setContentView(content);
        Window window=dialog.getWindow();if(window!=null){window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));window.setGravity(Gravity.BOTTOM);window.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);WindowManager.LayoutParams attrs=window.getAttributes();attrs.dimAmount=.35f;window.setAttributes(attrs);}
        dialog.show();if(window!=null)window.setLayout(WindowManager.LayoutParams.MATCH_PARENT,WindowManager.LayoutParams.WRAP_CONTENT);return dialog;
    }
    private LinearLayout sheetPanel(){LinearLayout panel=new LinearLayout(this);panel.setOrientation(LinearLayout.VERTICAL);panel.setPadding(dp(20),dp(20),dp(20),dp(16));panel.setBackground(shape(WHITE,22,0));return panel;}
    private TextView sheetTitle(String title){TextView view=text(title,19,INK);view.setTypeface(Typeface.DEFAULT,Typeface.BOLD);return view;}
    private ScrollView sheetScroll(View body){
        ScrollView scroll=new ScrollView(this){@Override protected void onMeasure(int w,int h){int max=(int)(getResources().getDisplayMetrics().heightPixels*.52f);if(View.MeasureSpec.getMode(h)!=View.MeasureSpec.UNSPECIFIED)max=Math.min(max,View.MeasureSpec.getSize(h));super.onMeasure(w,View.MeasureSpec.makeMeasureSpec(max,View.MeasureSpec.AT_MOST));}};
        scroll.setFillViewport(false);scroll.addView(body);return scroll;
    }
    private JSONObject price(JSONObject s){JSONArray p=s.optJSONArray("periods");if(p==null)return null;for(int i=0;i<p.length();i++){JSONObject r=p.optJSONObject(i);if(r==null)continue;int start=parse(r.optString("start")),end=parse(r.optString("end"));if(i==p.length()-1&&(end==0||end==1439))end=1440;if(start>=0&&start<=minute&&minute<end)return r;}return null;}
    private void renderPreservingScroll(){if(listScroll==null)return;int y=listScroll.getScrollY();render();listScroll.post(()->listScroll.scrollTo(0,y));}
    private void render(){if(rows==null)return;listScroll.scrollTo(0,0);locationButton.setText(converted==null?"定位":"重新定位");updateSortButton(priceSortButton,priceSortChosen?(priceDescending?"价格最高 ▾":"价格最低 ▾"):"价格排序 ▾",priceSortChosen);updateSortButton(distanceSortButton,distanceSortChosen?(distanceDescending?"距离最远 ▾":"距离最近 ▾"):"距离排序 ▾",distanceSortChosen);updateSortButton(distanceFilterButton,distanceLimit==0?"不限距离 ▾":(distanceLimit/1000)+" km 内 ▾",distanceLimit!=0);timeLabel.setText(String.format(Locale.CHINA,"到站时间  %02d:%02d",minute/60,minute%60));rows.removeAllViews();String q=search.getText().toString().trim().toLowerCase(Locale.ROOT);ArrayList<JSONObject> all=new ArrayList<>();for(int i=0;i<stations.length();i++){JSONObject s=stations.optJSONObject(i);if(s!=null&&(s.optString("name")+s.optString("address")+s.optString("provider")).toLowerCase(Locale.ROOT).contains(q)&&(distanceLimit==0||distanceMeters(s)<=distanceLimit))all.add(s);}
        Collections.sort(all,(a,b)->compareSort(a,b));
        String order=sortByDistance?(distanceDescending?"距离由远到近":"距离由近到远"):(priceDescending?"价格由高到低":"价格由低到高");
        String range=distanceLimit==0?"不限距离":(distanceLimit/1000)+"km内";
        summary.setText((distanceLimit>0&&converted==null?"等待定位":"共 "+all.size()+" 座")+" · "+order+" · "+range);
        if(all.isEmpty())rows.addView(text(distanceLimit>0&&converted==null?"请先定位，获取位置后显示附近站点":"没有找到符合条件的站点",15,MUTED));
        for(JSONObject s:all){LinearLayout card=new LinearLayout(this);card.setOrientation(LinearLayout.VERTICAL);card.setPadding(dp(15),dp(14),dp(15),dp(12));card.setBackground(shape(WHITE,16,LINE));LinearLayout.LayoutParams cp=new LinearLayout.LayoutParams(-1,-2);cp.bottomMargin=dp(9);rows.addView(card,cp);
            LinearLayout top=new LinearLayout(this);top.setGravity(Gravity.TOP);card.addView(top);
            LinearLayout nameColumn=new LinearLayout(this);nameColumn.setOrientation(LinearLayout.VERTICAL);top.addView(nameColumn,new LinearLayout.LayoutParams(0,-2,1));
            TextView name=text(s.optString("name","未命名站点"),15,INK);name.setTypeface(Typeface.DEFAULT,Typeface.BOLD);name.setLineSpacing(dp(3),1f);nameColumn.addView(name);
            TextView meta=text(distance(s)+"   ·   "+s.optString("type","类型未知"),12,GREEN);meta.setPadding(0,dp(7),0,0);nameColumn.addView(meta);
            JSONObject p=price(s);String amountText=p==null||p.isNull("reference")?"暂无报价":String.format(Locale.CHINA,"%.2f",p.optDouble("reference",0));
            LinearLayout priceColumn=new LinearLayout(this);priceColumn.setGravity(Gravity.RIGHT);priceColumn.setOrientation(LinearLayout.VERTICAL);LinearLayout.LayoutParams pcp=new LinearLayout.LayoutParams(-2,-2);pcp.leftMargin=dp(12);top.addView(priceColumn,pcp);
            TextView amount=text(amountText,23,ACCENT);amount.setTypeface(Typeface.create("sans-serif-medium",Typeface.NORMAL));priceColumn.addView(amount);TextView unit=text("元/度  参考价",10,MUTED);unit.setPadding(0,dp(4),0,0);priceColumn.addView(unit);
            TextView addr=text(s.optString("address","地址未知"),12,MUTED);addr.setPadding(0,dp(10),0,0);addr.setMaxLines(2);addr.setEllipsize(TextUtils.TruncateAt.END);card.addView(addr);
            String observed=s.optString("observedAt","").replace('T',' ');if(observed.length()>16)observed=observed.substring(0,16);
            LinearLayout actions=new LinearLayout(this);actions.setGravity(Gravity.CENTER_VERTICAL);card.addView(actions,margin(-1,dp(38),10,0));
            TextView timestamp=text("采集 "+(observed.isEmpty()?"未知":observed),11,MUTED);actions.addView(timestamp,new LinearLayout.LayoutParams(0,-2,1));
            Button detail=button("分时价");detail.setTextSize(12);detail.setBackgroundColor(Color.TRANSPARENT);actions.addView(detail,new LinearLayout.LayoutParams(dp(66),dp(38)));detail.setOnClickListener(v->showPeriods(s));
            Button map=button("地图");map.setTextSize(12);actions.addView(map,new LinearLayout.LayoutParams(dp(62),dp(38)));map.setOnClickListener(v->openMap(s));
        }
    }
    private int compareSort(JSONObject a,JSONObject b){
        double x=sortByDistance?distanceMeters(a):value(a),y=sortByDistance?distanceMeters(b):value(b);
        boolean xMissing=Double.isNaN(x)||Double.isInfinite(x),yMissing=Double.isNaN(y)||Double.isInfinite(y);
        if(xMissing||yMissing)return xMissing==yMissing?0:(xMissing?1:-1);
        return (sortByDistance?distanceDescending:priceDescending)?Double.compare(y,x):Double.compare(x,y);
    }
    private double value(JSONObject s){JSONObject p=price(s);return p==null||!p.has("reference")||p.isNull("reference")?Double.NaN:p.optDouble("reference",Double.NaN);}
    private double distanceMeters(JSONObject s){if(converted==null||!s.has("latitude")||s.isNull("latitude")||!s.has("longitude")||s.isNull("longitude"))return Double.POSITIVE_INFINITY;double lat=s.optDouble("latitude",Double.NaN),lon=s.optDouble("longitude",Double.NaN);if(Double.isNaN(lat)||Double.isNaN(lon))return Double.POSITIVE_INFINITY;float[] result=new float[1];Location.distanceBetween(converted[0],converted[1],lat,lon,result);return result[0];}
    private String distance(JSONObject s){if(converted==null)return "距离未知";double meters=distanceMeters(s);if(Double.isInfinite(meters))return "暂无坐标";return meters<1000?String.format(Locale.CHINA,"%.0f 米",meters):String.format(Locale.CHINA,"%.1f 公里",meters/1000);}
    private void showPeriods(JSONObject s){
        LinearLayout panel=sheetPanel();panel.addView(sheetTitle("分时价格"));TextView station=text(s.optString("name","充电站"),13,MUTED);station.setPadding(0,dp(7),0,dp(8));panel.addView(station);
        LinearLayout list=new LinearLayout(this);list.setOrientation(LinearLayout.VERTICAL);JSONArray prices=s.optJSONArray("periods");
        if(prices==null||prices.length()==0)list.addView(text("暂无分时价格",14,MUTED));
        if(prices!=null)for(int i=0;i<prices.length();i++){
            JSONObject row=prices.optJSONObject(i);if(row==null)continue;
            LinearLayout block=new LinearLayout(this);block.setOrientation(LinearLayout.VERTICAL);block.setPadding(dp(12),dp(11),dp(12),dp(11));block.setBackground(shape(CANVAS,12,0));list.addView(block,margin(-1,-2,0,7));
            LinearLayout line=new LinearLayout(this);line.setGravity(Gravity.CENTER_VERTICAL);block.addView(line);TextView period=text(row.optString("start")+" – "+row.optString("end"),14,INK);period.setTypeface(Typeface.DEFAULT,Typeface.BOLD);line.addView(period,new LinearLayout.LayoutParams(0,-2,1));
            String value=row.has("reference")&&!row.isNull("reference")?String.format(Locale.CHINA,"%.2f 元/度",row.optDouble("reference")):"暂无报价";TextView price=text(value,16,GREEN);price.setTypeface(Typeface.DEFAULT,Typeface.BOLD);line.addView(price);
            if(row.has("electricity")&&!row.isNull("electricity")&&row.has("service")&&!row.isNull("service")){TextView components=text(String.format(Locale.CHINA,"电费 %.2f  +  服务费 %.2f 元/度",row.optDouble("electricity"),row.optDouble("service")),12,MUTED);components.setPadding(0,dp(6),0,0);block.addView(components);}
        }
        panel.addView(sheetScroll(list),new LinearLayout.LayoutParams(-1,-2));TextView note=text("价格来自最近一次采集，实际收费以站点为准。",11,MUTED);panel.addView(note,margin(-1,-2,7,4));
        Button close=button("关闭");close.setBackground(touchShape(TEAL_PALE,12,0));panel.addView(close,margin(-1,dp(46),7,0));android.app.Dialog dialog=bottomSheet(panel);close.setOnClickListener(v->dialog.dismiss());
    }
    private void openMap(JSONObject s){
        String name=s.optString("name"),address=s.optString("address");
        double latitude=s.optDouble("latitude",Double.NaN),longitude=s.optDouble("longitude",Double.NaN);
        boolean hasCoordinates=!Double.isNaN(latitude)&&!Double.isInfinite(latitude)&&!Double.isNaN(longitude)&&!Double.isInfinite(longitude)&&latitude>=-90&&latitude<=90&&longitude>=-180&&longitude<=180;
        Uri.Builder nativeUri;
        if(hasCoordinates){
            nativeUri=Uri.parse("androidamap://viewMap").buildUpon().appendQueryParameter("sourceApplication","电价雷达")
                .appendQueryParameter("poiname",name).appendQueryParameter("lat",Double.toString(latitude))
                .appendQueryParameter("lon",Double.toString(longitude)).appendQueryParameter("dev","0");
        }else{
            nativeUri=Uri.parse("androidamap://poi").buildUpon().appendQueryParameter("sourceApplication","电价雷达")
                .appendQueryParameter("keywords",name).appendQueryParameter("dev","0");
        }
        try{
            Intent intent=new Intent(Intent.ACTION_VIEW,nativeUri.build());
            intent.setPackage("com.autonavi.minimap");
            startActivity(intent);
            return;
        }catch(android.content.ActivityNotFoundException|SecurityException ignored){ }
        Uri.Builder webUri;
        if(hasCoordinates){
            webUri=Uri.parse("https://uri.amap.com/marker").buildUpon().appendQueryParameter("position",longitude+","+latitude)
                .appendQueryParameter("coordinate","gaode").appendQueryParameter("name",name);
        }else{
            webUri=Uri.parse("https://uri.amap.com/search").buildUpon().appendQueryParameter("keyword",name+" "+address).appendQueryParameter("city","南通市");
        }
        webUri.appendQueryParameter("src","电价雷达").appendQueryParameter("callnative","1");
        try{startActivity(new Intent(Intent.ACTION_VIEW,webUri.build()));}
        catch(android.content.ActivityNotFoundException|SecurityException e){Toast.makeText(this,"无法打开地图，请安装高德地图或浏览器",Toast.LENGTH_LONG).show();}
    }
    private static double[] gcj(double lat,double lon){if(lon<72.004||lon>137.8347||lat<0.8293||lat>55.8271)return new double[]{lat,lon};double x=lon-105,y=lat-35;double dLat=-100+2*x+3*y+.2*y*y+.1*x*y+.2*Math.sqrt(Math.abs(x));dLat+=(20*Math.sin(6*x*Math.PI)+20*Math.sin(2*x*Math.PI))*2/3;dLat+=(20*Math.sin(y*Math.PI)+40*Math.sin(y/3*Math.PI))*2/3;dLat+=(160*Math.sin(y/12*Math.PI)+320*Math.sin(y*Math.PI/30))*2/3;double dLon=300+x+2*y+.1*x*x+.1*x*y+.1*Math.sqrt(Math.abs(x));dLon+=(20*Math.sin(6*x*Math.PI)+20*Math.sin(2*x*Math.PI))*2/3;dLon+=(20*Math.sin(x*Math.PI)+40*Math.sin(x/3*Math.PI))*2/3;dLon+=(150*Math.sin(x/12*Math.PI)+300*Math.sin(x/30*Math.PI))*2/3;double rad=lat/180*Math.PI,magic=Math.sin(rad);magic=1-.00669342162296594323*magic*magic;double sqrt=Math.sqrt(magic);dLat=dLat*180/((6378245*(1-.00669342162296594323))/(magic*sqrt)*Math.PI);dLon=dLon*180/(6378245/sqrt*Math.cos(rad)*Math.PI);return new double[]{lat+dLat,lon+dLon};}
}
