from datetime import datetime, timedelta
from sqlalchemy import text
from app import engine

IMG=lambda ident: f'https://images.unsplash.com/{ident}?auto=format&fit=crop&w=1200&q=85'
bikes=[
('Royal Enfield','Classic 350',2022,8420,'photo-1591637333184-19aa84b3e01f',140000,500,-60,134),
('KTM','Duke 390',2023,5180,'photo-1449426468159-d96dbf08f19f',240000,2000,-90,45),
('Yamaha','R15 V4',2022,11240,'photo-1588627541420-fce3f661b779',145000,1000,-30,107),
('Bajaj','Pulsar NS200',2021,16900,'photo-1568772585407-9361f9bf3a87',90000,500,-15,322),
('Honda','CB350',2023,4650,'photo-1558981403-c5f9899a28bc',180000,1000,-45,198),
('TVS','Apache RTR 200',2022,9860,'photo-1609630875171-b1321377ee65',105000,500,-20,260),
('Suzuki','Gixxer SF 250',2022,7300,'photo-1558981403-c5f9899a28bc',120000,500,1440,1800),
('Kawasaki','Ninja 300',2021,12100,'photo-1449426468159-d96dbf08f19f',230000,2000,1500,2100),
('Hero','Xpulse 200',2021,15200,'photo-1609630875171-b1321377ee65',85000,500,-600,-120),
]
with engine.begin() as conn:
    count=conn.execute(text('SELECT COUNT(*) FROM auctions')).scalar_one()
    if count:
        print('Auctions already exist. No demo data inserted.'); raise SystemExit(0)
    for make,model,year,km,img,start,inc,starts_in,ends_in in bikes:
        bike=conn.execute(text('INSERT INTO bikes (make,model,year,mileage_km,condition_notes,image_url) VALUES (:make,:model,:year,:km,:notes,:img)'), {'make':make,'model':model,'year':year,'km':km,'notes':'Well maintained with service history. Minor cosmetic wear only.','img':IMG(img)})
        status='ended' if ends_in<=0 else ('scheduled' if starts_in>0 else 'live')
        conn.execute(text('''INSERT INTO auctions (bike_id,starting_price,min_increment,current_price,status,starts_at,ends_at)
        VALUES (:bike,:start,:inc,:start,:status,DATE_ADD(UTC_TIMESTAMP(),INTERVAL :starts MINUTE),DATE_ADD(UTC_TIMESTAMP(),INTERVAL :ends MINUTE))'''), {'bike':bike.lastrowid,'start':start,'inc':inc,'status':status,'starts':starts_in,'ends':ends_in})
print(f'Seeded {len(bikes)} bikes and auctions.')
