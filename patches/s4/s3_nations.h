#ifndef S4R_S3_NATIONS_H
#define S4R_S3_NATIONS_H

#include <stdbool.h>
#include <stdint.h>

/* patches/s4/s3_nations.c */
bool s3_nations_active(void);

/* patches/s4/s3_campaigns.c */
bool s3_campaigns_available(void);
bool s3_campaigns_is_mode(void);
bool s3_campaigns_is_active_map(void);
void s3_campaigns_enter(void);
void s3_campaigns_leave(void);
void s3_campaigns_set_dlg9_controls(uint16_t camp_first_id, uint16_t diff_label_id,
                                    uint16_t diff_norm_id, uint16_t diff_hard_id);
bool s3_campaigns_init_dlg9(void);

#endif
