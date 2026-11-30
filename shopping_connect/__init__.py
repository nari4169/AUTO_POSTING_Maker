"""네이버 쇼핑 커넥트(브랜드커넥트 제휴) 상품 목록 받기 — autopost 후속편 예제.

⚠️ 공식 공개 API 가 아닙니다. 브랜드커넥트 웹(brandconnect.naver.com)이 화면을 그릴 때 부르는
   내부 주소(gw-brandconnect.naver.com)를, 내가 로그인한 네이버 세션으로 똑같이 부릅니다.
   네이버가 주소나 응답 모양을 바꾸면 예고 없이 동작이 멈출 수 있습니다.

    python -m shopping_connect.fetch --check                         # 로그인 세션·채널 ID 확인
    python -m shopping_connect.fetch --query "무선 이어폰"            # 상품 목록 보기(아무것도 저장하지 않음)
    python -m shopping_connect.fetch --category 50000003              # 카테고리 추천 상품 보기
    python -m shopping_connect.fetch --query "무선 이어폰" --save     # 제휴 링크를 받아 글감 파일에 저장

저장한 글감 파일은 .env 에서 SOURCE_TYPE=shopping_connect 로 바꾸면 Threads·릴스·네이버 블로그가 그대로 씁니다.
"""
